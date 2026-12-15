"""Exercise startup only in generated databases, never rewrite the supplied test DB."""

import asyncio
import os
from uuid import uuid4

import asyncpg
import pytest

from gaswise.providers.storage.migrations import MigrationError, migrate, migration_files

DSN = os.environ.get("GASWISE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="Requires disposable PostgreSQL with CREATEDB")
BASELINE = migration_files()[0].read_text()
# Restore the previous image's removed statement at its original location.
BACKFILL = """-- Existing validated public descriptors need the same cost model as new ones.
UPDATE gaswise.warm_queries SET request_cost=CASE source
    WHEN 'gasbuddy' THEN 1+COALESCE((substring(raw_key FROM position('{' IN raw_key))::jsonb->>'max_pages')::int,1)
    WHEN 'maps' THEN 1+COALESCE((substring(raw_key FROM position('{' IN raw_key))::jsonb->>'detail_limit')::int,0)
    WHEN 'waze' THEN 3 ELSE 1 END;
"""
MARKER = "ALTER TABLE gaswise.base_collection_jobs ADD COLUMN IF NOT EXISTS schedule_inherited_from"
LEGACY = BASELINE.replace(MARKER, BACKFILL + "\n" + MARKER)


@pytest.fixture
async def pool():
    name = "gw_migration_" + uuid4().hex
    async with asyncpg.create_pool(DSN, min_size=1, max_size=1) as admin:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            async with asyncpg.create_pool(DSN, database=name, min_size=1, max_size=3) as db:
                assert await db.fetchval("SELECT current_database()") == name
                yield db
        finally:
            await admin.execute(f"DROP DATABASE {name}")


async def versions(pool):
    return [row[0] for row in await pool.fetch("SELECT version FROM gaswise.schema_migrations ORDER BY version")]


async def test_concurrent_install_and_previous_image(pool):
    await asyncio.gather(migrate(pool), migrate(pool))
    expected = list(range(1, len(migration_files()) + 1))
    assert await versions(pool) == expected
    await pool.execute(LEGACY)
    await migrate(pool)
    assert await versions(pool) == expected


async def test_alias_expansion_remains_compatible_with_previous_runner(pool):
    previous = migration_files()[:2]
    await migrate(pool, previous)
    await migrate(pool)
    await pool.execute("INSERT INTO gaswise.station_aliases(alias_id,canonical_id) VALUES ('old','new')")
    await migrate(pool, previous)
    assert await pool.fetchval("SELECT canonical_id FROM gaswise.station_aliases WHERE alias_id='old'") == "new"


async def test_adopt_once_across_batches(pool):
    await pool.execute(LEGACY)
    await pool.execute("""
        INSERT INTO gaswise.warm_queries(key, source, raw_key, next_due)
        SELECT lpad(i::text,64,'0'), 'gasbuddy', 'gasbuddy:{"max_pages":4}', now()
        FROM generate_series(1,1001) i
    """)
    await migrate(pool, migration_files()[:3])
    assert await pool.fetchval("SELECT count(*) FROM gaswise.warm_queries WHERE request_cost=5") == 1001
    await pool.execute("UPDATE gaswise.warm_queries SET request_cost=9")
    await migrate(pool, migration_files()[:3])
    assert await pool.fetchval("SELECT min(request_cost) FROM gaswise.warm_queries") == 9
    await migrate(pool)
    assert await pool.fetchval("SELECT count(*) FROM gaswise.warm_queries") == 0
    assert await pool.fetchval("SELECT count(*) FROM gaswise.warm_cells") == 0
    await migrate(pool, migration_files()[:3])
    assert await pool.fetchval("SELECT to_regclass('gaswise.warm_queries')") is not None


@pytest.mark.parametrize("change", [
    "DROP TABLE gaswise.quotes",
    "ALTER TABLE gaswise.warm_queries DROP COLUMN request_cost",
    "ALTER TABLE gaswise.warm_queries DROP CONSTRAINT warm_queries_pkey",
])
async def test_adoption_rejects_drift(pool, change):
    await pool.execute(LEGACY)
    await pool.execute(change)
    with pytest.raises(MigrationError, match="baseline 0001 mismatch"):
        await migrate(pool)
    assert not await pool.fetchval("SELECT to_regclass('gaswise.schema_migrations')")


async def test_failed_migration_retries_and_checksums_are_immutable(pool, tmp_path):
    path = tmp_path / "0003_retry.sql"
    files = [*migration_files()[:2], path]
    sql = "CREATE TABLE gaswise.probe(id integer);"
    path.write_text(sql + " SELECT 1/0;")
    with pytest.raises(MigrationError, match="0003 failed"):
        await migrate(pool, files)
    assert not await pool.fetchval("SELECT to_regclass('gaswise.probe')")
    assert await versions(pool) == [1, 2]
    path.write_text(sql)
    await migrate(pool, files)
    assert await versions(pool) == [1, 2, 3]
    path.write_text(sql + " SELECT 1;")
    with pytest.raises(MigrationError, match="checksum mismatch"):
        await migrate(pool, files)
