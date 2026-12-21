"""Versioned PostgreSQL startup. Keep the legacy advisory lock during rolling upgrades."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).parent
DIRECTORY = ROOT / "migrations"
LOCK = 743103131
RETIRED_BASELINE_TABLES = frozenset({"station_history"})


class MigrationError(RuntimeError):
    """Safe to display at startup. Never include query arguments or connection details."""


def migration_files():
    # Keep schema.sql at its historical path for standalone smoke checks.
    return [ROOT / "schema.sql", *sorted(DIRECTORY.glob("[0-9][0-9][0-9][0-9]_*.sql"))]


async def catalog(connection):
    rows = await connection.fetch((DIRECTORY / "catalog.sql").read_text())
    return {row["name"]: [row["columns"], row["keys"]] for row in rows}


async def adopt(connection):
    actual = await catalog(connection)
    if not actual:
        return False
    expected = json.loads((DIRECTORY / "baseline.json").read_text())
    for table, shape in expected.items():
        if actual.get(table) != shape:
            raise MigrationError(f"GasWise baseline 0001 mismatch at {table}: check columns and keys")
    unexpected = actual.keys() - expected.keys() - RETIRED_BASELINE_TABLES
    if unexpected:
        raise MigrationError("GasWise baseline 0001 has unexpected tables")
    return True


async def migrate(pool, paths=None):
    files = migration_files() if paths is None else paths
    async with pool.acquire() as connection:
        await connection.execute("SELECT pg_advisory_lock($1)", LOCK)
        try:
            await apply_pending(connection, files)
        finally:
            await connection.execute("SELECT pg_advisory_unlock($1)", LOCK)


async def apply_pending(connection, files):
    ledger = await connection.fetchval("SELECT to_regclass('gaswise.schema_migrations')")
    applied = dict(await connection.fetch("SELECT version, checksum FROM gaswise.schema_migrations")) if ledger else {}
    if set(applied) != set(range(1, len(applied) + 1)):
        raise MigrationError("GasWise migration history has a gap")
    for version, path in enumerate(files, 1):
        if version > 1 and not path.name.startswith(f"{version:04d}_"):
            raise MigrationError(f"Expected GasWise migration {version:04d}")
        sql = path.read_bytes()
        checksum = hashlib.sha256(sql).hexdigest()
        if version in applied:
            if applied[version] != checksum:
                raise MigrationError(f"GasWise migration {version:04d} checksum mismatch")
            continue
        try:
            async with connection.transaction():
                await connection.execute("SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='9s'")
                if version == 1:
                    await connection.execute("CREATE SCHEMA IF NOT EXISTS gaswise")
                    if not await adopt(connection):
                        await connection.execute(sql.decode())
                    await connection.execute("""
                        CREATE TABLE IF NOT EXISTS gaswise.schema_migrations (
                            version integer PRIMARY KEY, checksum text NOT NULL,
                            applied_at timestamptz NOT NULL DEFAULT now()
                        )
                    """)
                else:
                    await connection.execute(sql.decode())
                await connection.execute(
                    "INSERT INTO gaswise.schema_migrations(version, checksum) VALUES ($1, $2)", version, checksum
                )
        except MigrationError:
            raise
        except Exception as exc:
            raise MigrationError(f"GasWise migration {version:04d} failed ({type(exc).__name__})") from None
