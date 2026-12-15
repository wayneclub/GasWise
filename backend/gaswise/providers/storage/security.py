"""Installation-wide secrets repository."""
import secrets
from datetime import datetime

from gaswise.shared.signing import ROTATION_WINDOW, SigningKeys, signing_id


class SecurityRepository:
    def __init__(self, pool):
        self.pool = pool

    async def snapshot_signing_key(self):
        return (await self.snapshot_keys()).current

    async def snapshot_keys(self, requested: int | None = None) -> SigningKeys:
        """Serialize startup rotations. A restart must never extend the grace period."""
        async with self.pool.acquire() as db, db.transaction():
            # Existing deployments have only the v1 row. Lock the generation cursor
            # before creating or reading any keys, including during concurrent boots.
            initialized = await db.fetchval("""
                INSERT INTO gaswise.runtime_secrets(name,value)
                VALUES ('snapshot-generation',$1) ON CONFLICT DO NOTHING RETURNING true
            """, b"1")
            version = int(await db.fetchval("""
                SELECT value FROM gaswise.runtime_secrets WHERE name='snapshot-generation' FOR UPDATE
            """))
            now = await db.fetchval("SELECT clock_timestamp()")
            if requested is not None and requested not in (version, version + 1):
                raise ValueError("Snapshot signing version must match or advance by one")

            async def read(name):
                return await db.fetchval("SELECT value FROM gaswise.runtime_secrets WHERE name=$1", name)

            async def insert(name, value):
                await db.execute("INSERT INTO gaswise.runtime_secrets(name,value) VALUES($1,$2)", name, value)

            current = await read(signing_id(version))
            if current is None:
                if not initialized or version != 1:
                    raise RuntimeError("Missing current snapshot signing key")
                current = secrets.token_bytes(32)
                await insert(signing_id(version), current)
            until = None
            if version > 1:
                until = datetime.fromisoformat((await read(f"snapshot-grace-v{version}")).decode())
            if requested == version + 1:
                if until and now < until:
                    raise ValueError("Previous snapshot rotation still in progress")
                version += 1
                current = secrets.token_bytes(32)
                until = now + ROTATION_WINDOW
                await insert(signing_id(version), current)
                await insert(f"snapshot-grace-v{version}", until.isoformat().encode())
                await db.execute("UPDATE gaswise.runtime_secrets SET value=$1 WHERE name='snapshot-generation'",
                                 str(version).encode())
            previous = None
            if until and now < until:
                previous = await read(signing_id(version - 1))
                if previous is None:
                    raise RuntimeError("Missing previous snapshot signing key")
            return SigningKeys(current, version, previous, until)
