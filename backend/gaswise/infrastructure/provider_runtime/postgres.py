"""Shared response cache and provider request limits repository."""
import json

from gaswise.domain.pricing.cache_policy import prune_quotes
from gaswise.domain.pricing.cache_port import CachedQuery
from gaswise.domain.pricing.daily_ramp import reviewed_limit
from gaswise.shared.background_policy import optional_allowance
from gaswise.shared.errors import ProviderError


class ProviderRuntimeRepository:
    def __init__(self, pool):
        self.pool = pool

    async def read(self, key):
        row = await self.pool.fetchrow("""
            SELECT payload, fetched_at, fresh_until > now() AS fresh, stale_until > now() AS usable,
                CASE WHEN failure_until>now() THEN failure_code END AS failure
            FROM gaswise.query_cache WHERE key=$1
        """, key)
        if row is None:
            return None
        return CachedQuery(prune_quotes(json.loads(row["payload"])) if row["payload"] is not None else None,
                           bool(row["fresh"]) and row["payload"] is not None,
                           bool(row["usable"]) and row["payload"] is not None, row["fetched_at"], row["failure"])

    async def claim(self, key, source, owner):
        # A lease replaces a long-held transaction while network I/O is in progress.
        claimed = await self.pool.fetchval("""
            INSERT INTO gaswise.query_cache (key, source, lease_owner, lease_until)
            VALUES ($1, $2, $3, now() + interval '120 seconds')
            ON CONFLICT (key) DO UPDATE SET lease_owner=$3, lease_until=now() + interval '120 seconds',
                failure_code=NULL,failure_until=NULL
            WHERE (query_cache.lease_until IS NULL OR query_cache.lease_until <= now())
                AND (query_cache.failure_until IS NULL OR query_cache.failure_until<=now())
            RETURNING key
        """, key, source, owner)
        return claimed is not None

    async def fail(self, key, owner, reason):
        await self.pool.execute("""
            UPDATE gaswise.query_cache SET failure_code=$3,failure_until=now()+interval '30 seconds'
            WHERE key=$1 AND lease_owner=$2 AND lease_until > clock_timestamp()
        """, key, owner, reason)

    async def renew(self, key, owner):
        renewed = await self.pool.fetchval("""
            UPDATE gaswise.query_cache SET lease_until=now()+interval '120 seconds'
            WHERE key=$1 AND lease_owner=$2 AND lease_until > clock_timestamp() RETURNING key
        """,key,owner)
        return renewed is not None

    async def release(self, key, owner):
        await self.pool.execute("""
            UPDATE gaswise.query_cache SET lease_owner=NULL, lease_until=now() + interval '30 seconds'
            WHERE key=$1 AND lease_owner=$2 AND lease_until > clock_timestamp()
        """, key, owner)

    async def save_response(self, connection, key, owner, payload, fresh_seconds):
        return await connection.fetchval("""
            UPDATE gaswise.query_cache SET payload=$3::jsonb, fetched_at=now(),
            fresh_until=now() + $4 * interval '1 second',
            stale_until=now() + interval '1 hour', lease_owner=NULL, lease_until=NULL,
            failure_code=NULL,failure_until=NULL
            WHERE key=$1 AND lease_owner=$2 AND lease_until > clock_timestamp() RETURNING fetched_at
        """, key, owner, json.dumps(payload), fresh_seconds)

    async def inventory_seed_rows(self, connection):
        return await connection.fetch("""
            SELECT source,payload,fetched_at FROM gaswise.query_cache
            WHERE payload IS NOT NULL AND fetched_at IS NOT NULL
        """)

    @staticmethod
    async def lock_source(connection, source):
        await connection.fetchrow("SELECT source FROM gaswise.source_limits WHERE source=$1 FOR UPDATE", source)

    @staticmethod
    async def lock_sources(connection, sources):
        await connection.fetch("SELECT source FROM gaswise.source_limits WHERE source=ANY($1::text[]) ORDER BY source FOR UPDATE", sources)

    @staticmethod
    async def reserve_job(connection, source, request_reserve):
        await connection.execute("""UPDATE gaswise.source_limits SET
            background_next_job_at=now()+($2::double precision*86400/GREATEST(1,adaptive_daily_limit))*interval '1 second'
            WHERE source=$1 AND background_job_pacing AND adaptive_daily_limit IS NOT NULL""",
            source, request_reserve)

    @staticmethod
    async def record_collection_failure(connection, source):
        await connection.execute("""UPDATE gaswise.source_limits SET last_collection_failure_at=now(),
            daily_review_at=CASE WHEN adaptive_daily_limit IS NULL THEN daily_review_at ELSE now() END,
            daily_review_requests=0 WHERE source=$1""", source)

    async def configure_background_pacing(self, source, enabled):
        await self.pool.execute("""
            INSERT INTO gaswise.source_limits(source,background_job_pacing) VALUES($1,$2)
            ON CONFLICT(source) DO UPDATE SET background_job_pacing=$2
        """, source, enabled)

    async def configure_daily_ramp(self, sources, initial, floor, ceiling):
        async with self.pool.acquire() as connection, connection.transaction():
            for source in sources:
                await connection.execute("""
                    INSERT INTO gaswise.source_limits(source,adaptive_daily_limit,adaptive_daily_floor,
                        adaptive_daily_max,daily_review_at) VALUES($1,$2,$3,$4,now())
                    ON CONFLICT(source) DO UPDATE SET
                        adaptive_daily_limit=LEAST($4,GREATEST($3,COALESCE(source_limits.adaptive_daily_limit,$2))),
                        adaptive_daily_floor=$3,adaptive_daily_max=$4,
                        daily_review_at=COALESCE(source_limits.daily_review_at,now())
                """, source, initial, floor, ceiling)

    async def disable_daily_ramp(self, sources):
        await self.pool.execute("UPDATE gaswise.source_limits SET adaptive_daily_limit=NULL WHERE source=ANY($1::text[])", sources)

    async def _review_daily(self, connection, row):
        row = dict(row)
        limit = reviewed_limit(row)
        if limit is not None:
            await connection.execute("""
                UPDATE gaswise.source_limits SET adaptive_daily_limit=$2,daily_review_at=now(),
                    daily_review_requests=0 WHERE source=$1
            """, row["source"], limit)
            row.update(adaptive_daily_limit=limit, daily_review_at=row["clock"], daily_review_requests=0)
        return row

    async def budget_state(self, source):
        async with self.pool.acquire() as connection, connection.transaction():
            row = await connection.fetchrow("SELECT *,now() AS clock FROM gaswise.source_limits WHERE source=$1 FOR UPDATE", source)
            if row is None:
                return {"used": 0,"background_used": 0,"background_day_used": 0,"window_seconds": 0,"blocked_seconds": 0}
            row = await self._review_daily(connection, row)
            age = (row["clock"] - row["window_start"]).total_seconds()
            day_age = (row["clock"] - row["background_day_start"]).total_seconds()
            reservation = await connection.fetchrow("""
                SELECT COALESCE(SUM(request_reserve),0) AS requests,
                    COALESCE(bool_or(next_due<=now()),false) AS due
                FROM gaswise.base_collection_jobs WHERE enabled AND mandatory AND source=$1
                    AND next_due <= $2::timestamptz + interval '24 hours'
            """, source, row["clock"] if day_age >= 86400 else row["background_day_start"])
            return {
                "mandatory_reserved_requests": reservation["requests"],
                "mandatory_due": reservation["due"],
                "background_job_pacing": row["background_job_pacing"],
                "background_next_job_at": row["background_next_job_at"],
                "background_pacing_seconds": max(0, (row["background_next_job_at"]-row["clock"]).total_seconds())
                    if row["background_job_pacing"] and row["background_next_job_at"] else 0,
                "used": row["request_count"] if age < 60 else 0,
                "background_used": row["background_count"] if age < 60 else 0,
                "background_day_used": row["background_day_count"] if day_age < 86400 else 0,
                "window_seconds": max(0,60-age),
                "blocked_seconds": max(0,(row["blocked_until"]-row["clock"]).total_seconds()) if row["blocked_until"] else 0,
                "background_usage": json.loads(row.get("background_usage", "{}")) if day_age < 86400 else {},
                "optional_daily_limit": optional_allowance(row["adaptive_daily_limit"])
                    if row["adaptive_daily_limit"] is not None else None,
                "daily_limit": row["adaptive_daily_limit"],
                "daily_ramp_floor": row["adaptive_daily_floor"] if row["adaptive_daily_limit"] is not None else None,
                "daily_ramp_max": row["adaptive_daily_max"] if row["adaptive_daily_limit"] is not None else None,
                "daily_review_at": row["daily_review_at"],
                "daily_review_requests": row["daily_review_requests"],
            }

    async def consume(self, source, limit, *, background=False, background_daily_limit=100, mandatory=False, purpose="demand"):
        if purpose not in {"city", "hotspot", "demand", "revalidation"}:
            raise ValueError("Unknown acquisition purpose")
        async with self.pool.acquire() as connection, connection.transaction():
            await connection.execute("INSERT INTO gaswise.source_limits(source) VALUES($1) ON CONFLICT DO NOTHING", source)
            row = await connection.fetchrow("""
                SELECT *, now() AS clock FROM gaswise.source_limits WHERE source=$1 FOR UPDATE
            """, source)
            row = await self._review_daily(connection, row)
            background_daily_limit = row["adaptive_daily_limit"] or background_daily_limit
            if row["blocked_until"] and row["blocked_until"] > row["clock"]:
                raise ProviderError(f"{source}_rate_limited")
            reset = (row["clock"] - row["window_start"]).total_seconds() >= 60
            day_reset = (row["clock"] - row["background_day_start"]).total_seconds() >= 86400
            used = 0 if reset else row["request_count"]
            bg_used = 0 if reset else row["background_count"]
            day_used = 0 if day_reset else row["background_day_count"]
            if used >= limit:
                raise ProviderError(f"{source}_request_budget_exhausted")
            if background and day_used >= background_daily_limit:
                raise ProviderError(f"{source}_background_daily_budget_exhausted")
            usage = {} if day_reset else json.loads(row.get("background_usage", "{}"))
            if background and purpose not in {"city", "hotspot"}:
                optional_used = sum(usage.get(name, 0) for name in ("demand", "revalidation"))
                if optional_used >= optional_allowance(background_daily_limit):
                    raise ProviderError(f"{source}_optional_daily_budget_exhausted")
            if background and not mandatory:
                reserved = await connection.fetchval("""
                    SELECT COALESCE(SUM(request_reserve),0) FROM gaswise.base_collection_jobs
                    WHERE enabled AND mandatory AND source=$1 AND next_due <= $2::timestamptz + interval '24 hours'
                """, source, row["clock"] if day_reset else row["background_day_start"])
                if day_used >= max(0, background_daily_limit - reserved):
                    raise ProviderError(f"{source}_mandatory_budget_reserved")
            if background and (used >= max(1, limit // 2) or bg_used >= max(1, limit // 5)):
                raise ProviderError(f"{source}_background_budget_exhausted")
            if background:
                usage[purpose] = usage.get(purpose, 0) + 1
            await connection.execute("""
                UPDATE gaswise.source_limits SET background_usage=$8::jsonb, request_count=$2, background_count=$4,
                window_start=CASE WHEN $3 THEN now() ELSE window_start END,
                background_day_count=$5,
                background_day_start=CASE WHEN $6 THEN now() ELSE background_day_start END,
                daily_review_requests=CASE WHEN $7 THEN daily_review_requests+1 ELSE daily_review_requests END,
                background_last_request_at=CASE WHEN $7 THEN now() ELSE background_last_request_at END WHERE source=$1
            """, source, used + 1, reset, bg_used + int(background), day_used + int(background), day_reset, background, json.dumps(usage))

    async def cooldown(self, source, retry_seconds=None):
        await self.pool.execute("""
            INSERT INTO gaswise.source_limits(source,blocked_until,failure_count,last_rejection_at)
            VALUES($1, now() + $2 * interval '1 second', 1,now())
            ON CONFLICT(source) DO UPDATE SET
            blocked_until=GREATEST(source_limits.blocked_until,
                now() + GREATEST($2, LEAST(3600, 120 * power(2, LEAST(source_limits.failure_count,5)))) * interval '1 second'),
            failure_count=LEAST(source_limits.failure_count+1,6),last_rejection_at=now(),
            adaptive_daily_limit=CASE WHEN source_limits.adaptive_daily_limit IS NULL THEN NULL
                ELSE GREATEST(source_limits.adaptive_daily_floor,source_limits.adaptive_daily_limit/2) END,
            daily_review_at=CASE WHEN source_limits.adaptive_daily_limit IS NULL THEN source_limits.daily_review_at ELSE now() END,
            daily_review_requests=0
        """, source, float(retry_seconds or 120))

    async def cleanup(self):
        await self.pool.execute("""
            DELETE FROM gaswise.query_cache WHERE
            (stale_until <= now() OR payload IS NULL) AND (lease_until IS NULL OR lease_until <= now())
        """)
        # Expired quotes must also disappear from still-live response blobs.
        # Stream rows instead of loading every blob; write all changes in one batch.
        changes = []
        async with self.pool.acquire() as connection, connection.transaction(readonly=True):
            async for row in connection.cursor("SELECT key,payload FROM gaswise.query_cache WHERE payload IS NOT NULL", prefetch=200):
                payload = json.loads(row["payload"])
                pruned = prune_quotes(payload)
                if pruned != payload:
                    changes.append((row["key"], json.dumps(pruned), row["payload"]))
        if changes:
            # The payload guard skips rows rewritten by a concurrent fetch since they were read.
            await self.pool.executemany("""
                UPDATE gaswise.query_cache SET payload=$2::jsonb WHERE key=$1 AND payload=$3::jsonb
            """, changes)
