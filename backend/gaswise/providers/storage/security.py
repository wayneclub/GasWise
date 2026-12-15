"""Installation-wide secrets repository."""
import secrets


class SecurityRepository:
    def __init__(self, pool):
        self.pool = pool

    async def snapshot_signing_key(self):
        return bytes(await self.pool.fetchval("""
            INSERT INTO gaswise.runtime_secrets(name,value) VALUES('snapshot-signing-v1',$1)
            ON CONFLICT(name) DO UPDATE SET value=gaswise.runtime_secrets.value RETURNING value
        """, secrets.token_bytes(32)))
