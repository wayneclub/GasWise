"""One ordered read for the exact candidate keys discovered in this search."""

import json


class LatestQuotes:
    def __init__(self, pool):
        self.pool = pool

    async def candidates(self, keys):
        if not keys:
            return {}
        rows = await self.pool.fetch("""
            SELECT k.ord-1 AS idx, q.payload, COALESCE(a.canonical_id,s.canonical_id) AS canonical_id,
                   h.last_seen_at >= k.fetched_at AND h.canonical_id IS NOT DISTINCT FROM k.canonical_id AS recorded
            FROM unnest($1::text[], $2::text[], $3::text[], $4::text[], $5::text[],
                        $6::text[], $7::timestamptz[], $8::text[])
                 WITH ORDINALITY k(source,station_id,fuel_type,payment_type,purchase_condition,
                                   observation_key,fetched_at,canonical_id,ord)
            JOIN gaswise.quotes q USING(source,station_id,fuel_type,payment_type,purchase_condition)
            JOIN gaswise.stations s USING(source,station_id)
            LEFT JOIN gaswise.station_aliases a ON a.alias_id=s.canonical_id
            LEFT JOIN gaswise.quote_history h ON h.observation_key=k.observation_key
            WHERE q.expires_at > now()
        """, *zip(*keys, strict=True))
        return {row["idx"]: (json.loads(row["payload"]), row["canonical_id"], bool(row["recorded"]))
                for row in rows}
