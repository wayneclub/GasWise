"""Recover missing quote candidates from surviving public cache responses.

From backend/ run uv run python ../scripts/diagnostics/rebuild_quotes.py with
GASWISE_DATABASE_URL set. The default stages candidates in a temporary table.
--apply only fills missing keys. Concurrent ingestion always wins.

History retains the key and price but merges attributes and has no original
payload or expiry. A full reconstruction is impossible when cache responses
have been evicted or the only observation came from direct enrichment. Skip
ambiguous keys and let normal refresh populate them, never invent provenance.
"""

import argparse
import asyncio
import json
import os

import asyncpg

from gaswise.domain.pricing.cache_policy import prune_quotes, public_quotes
from gaswise.providers.storage.ingestion import observation_rows
from gaswise.providers.storage.pricing import PricingRepository

KEYS = "source,station_id,fuel_type,payment_type,purchase_condition"


async def recover(connection, *, apply=False):
    async with connection.transaction():
        await connection.execute("SET LOCAL lock_timeout='2s'")
        now = await connection.fetchval("SELECT now()")
        await connection.execute("""
            CREATE TEMP TABLE recovered_quotes (LIKE gaswise.quotes INCLUDING INDEXES) ON COMMIT DROP
        """)
        pricing = PricingRepository(None)
        responses = 0
        async for row in connection.cursor("""
            SELECT payload FROM gaswise.query_cache WHERE payload IS NOT NULL
            ORDER BY fetched_at, key
        """, prefetch=25):
            payload = prune_quotes(json.loads(row["payload"]), now)
            _, prices, _ = observation_rows(public_quotes(payload), now)
            await pricing.write_candidates(connection, prices, staging=True)
            responses += 1

        # A newer observation may have survived only in history. A dated price
        # must also never be downgraded to a partial undated sighting on replay.
        await connection.execute("""
            DELETE FROM recovered_quotes q USING gaswise.quote_history h
            WHERE (q.source,q.station_id,q.fuel_type,q.payment_type,q.purchase_condition) =
                  (h.source,h.station_id,h.fuel_type,h.payment_type,h.purchase_condition)
              AND (h.last_seen_at > q.fetched_at OR
                   (h.reported_at > now()-interval '72 hours' AND
                    (q.reported_at IS NULL OR h.reported_at > q.reported_at)))
        """)
        missing = await connection.fetchval(f"""
            SELECT count(*) FROM recovered_quotes r LEFT JOIN gaswise.quotes q USING ({KEYS})
            WHERE q.source IS NULL
        """)
        inserted = 0
        if apply:
            inserted = await connection.fetchval(f"""
                WITH restored AS (
                    INSERT INTO gaswise.quotes
                    SELECT * FROM recovered_quotes WHERE expires_at > clock_timestamp()
                    ORDER BY {KEYS}
                    ON CONFLICT DO NOTHING RETURNING 1
                ) SELECT count(*) FROM restored
            """)
        await connection.execute("DROP TABLE pg_temp.recovered_quotes")
        return {"apply": apply, "responses": responses, "recoverable_missing": missing, "inserted": inserted,
                "lossless": False}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Insert only missing recoverable candidates")
    args = parser.parse_args()
    connection = await asyncpg.connect(os.environ["GASWISE_DATABASE_URL"], timeout=10)
    try:
        print(json.dumps(await recover(connection, apply=args.apply)))
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
