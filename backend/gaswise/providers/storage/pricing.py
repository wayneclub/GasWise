"""Quote candidates, daily observations and history repository."""
import json


class PricingRepository:
    def __init__(self, pool):
        self.pool = pool

    async def price_history(self, canonical_id, source, station_id, fuel_type, days):
        identity = "(canonical_id = $1 OR (source = $2 AND station_id = $3))" if canonical_id else "source = $1 AND station_id = $2"
        fuel_arg, days_arg = (4, 5) if canonical_id else (3, 4)
        args = (canonical_id, source, station_id, fuel_type, days) if canonical_id else (source, station_id, fuel_type, days)
        rows = await self.pool.fetch(f"""
            WITH observations AS (
                SELECT source,station_id,payment_type,purchase_condition,price_per_gallon,
                    reported_at,first_seen_at,attributes,'daily_check'::text AS observation_kind,
                    first_seen_at AS timeline_at,observation_key
                FROM gaswise.quote_daily WHERE {identity} AND fuel_type=${fuel_arg}
                UNION ALL
                SELECT source,station_id,payment_type,purchase_condition,price_per_gallon,
                    reported_at,first_seen_at,attributes,'report'::text,
                    COALESCE(reported_at,first_seen_at),observation_key
                FROM gaswise.quote_history h WHERE {identity} AND fuel_type=${fuel_arg}
                  AND NOT EXISTS(SELECT 1 FROM gaswise.quote_daily d
                    WHERE d.observation_key=h.observation_key
                      AND d.observed_day=(h.first_seen_at AT TIME ZONE 'America/Los_Angeles')::date)
            ) SELECT * FROM observations
            WHERE timeline_at >= now() - make_interval(days => ${days_arg}) AND timeline_at <= now()
            ORDER BY timeline_at DESC,observation_key LIMIT 1001
        """, *args)
        observations = []
        for row in rows[:1000]:
            attrs = json.loads(row["attributes"]) if isinstance(row["attributes"], str) else row["attributes"]
            observations.append({
                "source": row["source"], "station_id": row["station_id"],
                "payment_type": row["payment_type"], "condition": row["purchase_condition"],
                "price": str(row["price_per_gallon"]),
                "reported_at": row["reported_at"].isoformat() if row["reported_at"] else None,
                "observed_at": row["first_seen_at"].isoformat(),
                "observation_kind": row.get("observation_kind", "report"),
                "membership": attrs.get("membership_required"), "octane": attrs.get("octane"),
            })
        return {"observations": observations, "truncated": len(rows) > 1000}

    async def payment_history(self, keys, fuel_types):
        rows = await self.pool.fetch("""
            SELECT * FROM (
                SELECT canonical_id, source, station_id, fuel_type, payment_type,
                       price_per_gallon, reported_at, first_seen_at, attributes,
                       row_number() OVER (PARTITION BY canonical_id, fuel_type, payment_type,
                           purchase_condition ORDER BY reported_at DESC) AS position
                FROM gaswise.quote_history
                WHERE canonical_id = ANY($1::text[]) AND fuel_type = ANY($2::text[]) AND reported_at >= now() - interval '30 days'
                  AND payment_type IN ('cash','credit')
            ) history WHERE position <= 30
            ORDER BY canonical_id, position, reported_at DESC
        """, keys, fuel_types)
        result = {}
        for row in rows:
            try:
                attrs = json.loads(row["attributes"])
                if not isinstance(attrs, dict):
                    continue
            except (ValueError, TypeError):
                continue
            if not attrs.get("location") or not attrs.get("name"):
                continue
            quote = {**attrs, "id": row["station_id"], "canonical_id": row["canonical_id"],
                     "source": row["source"], "fuel_type": row["fuel_type"], "payment_type": row["payment_type"],
                     "price_per_gallon": str(row["price_per_gallon"]), "price_updated_at": row["reported_at"].isoformat(),
                     "fetched_at": row["first_seen_at"].isoformat()}
            bucket = result.setdefault(row["canonical_id"], [])
            if len(bucket) < 240:
                bucket.append(quote)
        return result


    async def write_observations(self, connection, prices, history):
        if prices:
            await connection.executemany("""
                INSERT INTO gaswise.quotes VALUES ($1,$2,$3,$4,$5,$6::jsonb,$7,$8,$9)
                ON CONFLICT (source,station_id,fuel_type,payment_type,purchase_condition)
                DO UPDATE SET payload=EXCLUDED.payload, reported_at=EXCLUDED.reported_at,
                fetched_at=EXCLUDED.fetched_at, expires_at=EXCLUDED.expires_at
                WHERE EXCLUDED.fetched_at > quotes.fetched_at AND (
                    quotes.reported_at IS NULL OR EXCLUDED.reported_at >= quotes.reported_at
                    OR quotes.expires_at <= now())
            """, prices)

        if history:
            await connection.executemany("""
                INSERT INTO gaswise.quote_history
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8::numeric,$9,$10,$10,$11::jsonb)
                ON CONFLICT (observation_key) DO UPDATE
                SET first_seen_at=LEAST(quote_history.first_seen_at, EXCLUDED.first_seen_at),
                    last_seen_at=GREATEST(quote_history.last_seen_at, EXCLUDED.last_seen_at),
                    canonical_id=COALESCE(EXCLUDED.canonical_id,quote_history.canonical_id),
                    attributes=quote_history.attributes || jsonb_strip_nulls(EXCLUDED.attributes)
            """, history)

            await connection.executemany("""
                INSERT INTO gaswise.quote_daily
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8::numeric,$9,$10,$10,$11::jsonb,
                    ($10::timestamptz AT TIME ZONE 'America/Los_Angeles')::date)
                ON CONFLICT(observation_key,observed_day) DO UPDATE
                SET first_seen_at=LEAST(quote_daily.first_seen_at,EXCLUDED.first_seen_at),
                    last_seen_at=GREATEST(quote_daily.last_seen_at,EXCLUDED.last_seen_at),
                    canonical_id=COALESCE(EXCLUDED.canonical_id,quote_daily.canonical_id),
                    attributes=quote_daily.attributes || jsonb_strip_nulls(EXCLUDED.attributes)
            """, history)

    async def cleanup(self):
        await self.pool.execute("DELETE FROM gaswise.quote_daily WHERE last_seen_at < now() - interval '90 days'")
        await self.pool.execute("DELETE FROM gaswise.quote_history WHERE last_seen_at < now() - interval '90 days'")
        await self.pool.execute("DELETE FROM gaswise.quotes WHERE expires_at <= now()")
