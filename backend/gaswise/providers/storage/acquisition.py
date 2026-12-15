"""Base jobs, inventory patrol, collection events and demand refresh repository."""
import json

import h3

from gaswise.contracts.common import Point
from gaswise.domain.pricing.cells import grid_points
from gaswise.domain.pricing.comparison import distance_meters

from .collection_events import CollectionEvents
from .hotspot_coverage import HotspotCoverage
from .provider_runtime import ProviderRuntimeRepository
from .unit_of_work import UnitOfWork
from .warm_queries import WarmQueries


class AcquisitionRepository(CollectionEvents, WarmQueries, HotspotCoverage):
    def __init__(self, pool):
        self.pool = pool

    async def configure_base_jobs(self, jobs):
        async with self.pool.acquire() as connection, connection.transaction():
            await connection.execute("SELECT pg_advisory_xact_lock(743103132)")
            await connection.execute("UPDATE gaswise.base_collection_jobs SET enabled=false WHERE NOT(id=ANY($1::text[]))", [job["id"] for job in jobs])
            # One set-based upsert instead of one round trip per job (last duplicate id wins, as before).
            jobs = list({job["id"]: job for job in jobs}.values())
            await connection.execute("""
                INSERT INTO gaswise.base_collection_jobs(id,base,source,fuel,descriptor,population_priority,mandatory,request_reserve)
                SELECT * FROM unnest($1::text[],$2::text[],$3::text[],$4::text[],$5::jsonb[],$6::int[],$7::bool[],$8::int[])
                ON CONFLICT(id) DO UPDATE SET enabled=true,
                next_due=CASE WHEN base_collection_jobs.descriptor IS DISTINCT FROM EXCLUDED.descriptor
                              THEN now() ELSE base_collection_jobs.next_due END,
                descriptor=EXCLUDED.descriptor,population_priority=EXCLUDED.population_priority,
                mandatory=EXCLUDED.mandatory,request_reserve=EXCLUDED.request_reserve
            """, [j["id"] for j in jobs], [j["base"] for j in jobs], [j["source"] for j in jobs],
                [j["fuel"] for j in jobs], [json.dumps(j["descriptor"]) for j in jobs],
                [j["population_priority"] for j in jobs], [j.get("mandatory", False) for j in jobs],
                [j.get("request_reserve", 1) for j in jobs])
            merged = [j for j in jobs if j["source"] == "maps" and j["fuel"] == "all"]
            if merged:
                # Only inherit compatible full old-grade coverage. Never overwrite
                # a running/newly completed job or invent a successful observation.
                await connection.execute("""
                    WITH target AS (
                        SELECT * FROM unnest($1::text[],$2::text[],$3::jsonb[]) AS t(id,base,descriptor)
                    ), prior AS (
                        SELECT target.id,min(p.last_success) AS checked,min(p.next_due) AS due,
                            array_agg(p.id ORDER BY p.fuel) AS parents
                        FROM target JOIN gaswise.base_collection_jobs p
                          ON p.base=target.base AND p.source='maps' AND p.fuel IN ('regular','premium')
                         AND p.descriptor-'fuel_type'-'detail_limit' = target.descriptor-'fuel_type'-'detail_limit'
                        GROUP BY target.id
                        HAVING count(*)=2 AND bool_and(p.last_success IS NOT NULL)
                    ) UPDATE gaswise.base_collection_jobs j SET last_success=prior.checked,next_due=prior.due,
                        schedule_inherited_from=prior.parents
                    FROM prior WHERE j.id=prior.id AND j.last_success IS NULL AND j.failures=0
                        AND (j.lease_until IS NULL OR j.lease_until<=now())
                """, [j["id"] for j in merged], [j["base"] for j in merged],
                    [json.dumps(j["descriptor"]) for j in merged])

    async def batch_progress(self):
        async with self.pool.acquire() as connection, connection.transaction(readonly=True):
            jobs = await connection.fetch("""
                SELECT source,count(*) FILTER(WHERE coverage_station_id IS NULL) AS city_jobs,
                    count(*) FILTER(WHERE next_due<=now()) AS due,
                    count(*) FILTER(WHERE lease_until>now()) AS leased,
                    min(last_success) AS oldest_success,max(last_success) AS newest_success,
                    max(GREATEST(0,extract(epoch FROM now()-next_due))) AS oldest_due_seconds,
                    COALESCE(sum(request_reserve) FILTER(WHERE coverage_station_id IS NULL),0)::int AS city_request_reserve
                FROM gaswise.base_collection_jobs WHERE enabled GROUP BY source ORDER BY source
            """)
            prices = await connection.fetch("""
                SELECT source,count(*) AS observations,
                    count(*) FILTER(WHERE reported_at IS NULL) AS undated,
                    count(*) FILTER(WHERE reported_at<now()-interval '24 hours') AS old_reports,
                    count(*) FILTER(WHERE reported_at>=now()-interval '24 hours') AS recent_reports
                FROM gaswise.quote_daily
                WHERE observed_day=(now() AT TIME ZONE 'America/Los_Angeles')::date GROUP BY source
            """)
        return {"jobs": [dict(row) for row in jobs], "daily_prices": [dict(row) for row in prices],
                "inventory_patrol": await self.inventory_patrol_status(),
                "semantics": "observations_are_not_unique_stations_or_verified_pump_prices"}

    async def base_jobs_pending(self, source):
        return await self.pool.fetchval("SELECT EXISTS(SELECT 1 FROM gaswise.base_collection_jobs WHERE enabled AND source=$1 AND next_due<=now())", source)

    async def claim_base_job(self, owner, sources):
        async with UnitOfWork(self.pool).transaction() as connection:
            # Serialize job-start reservations across workers; never hold locks during HTTP.
            await ProviderRuntimeRepository.lock_sources(connection, sources)
            job = await connection.fetchrow("""
                SELECT j.* FROM gaswise.base_collection_jobs j
                WHERE enabled AND next_due<=now() AND source=ANY($1::text[])
                  AND (lease_until IS NULL OR lease_until<=now())
                  AND (mandatory OR NOT EXISTS(SELECT 1 FROM gaswise.source_limits l WHERE l.source=j.source
                       AND l.background_job_pacing AND l.background_next_job_at>now()))
                ORDER BY mandatory DESC,
                    (10*ln(1+population_priority)/ln(10) + 2*GREATEST(0,EXTRACT(EPOCH FROM (now()-next_due))/3600)
                     + CASE WHEN last_success IS NULL THEN 30 ELSE 0 END) DESC,next_due,id
                FOR UPDATE SKIP LOCKED LIMIT 1
            """, sources)
            if job is None:
                return None
            if job['lease_owner'] is not None:
                await self._append_collection_run(connection, dict(job), job['lease_owner'], 'lease_expired')
            generation = await connection.fetchval("""
                UPDATE gaswise.base_collection_jobs SET lease_owner=$2,last_started_at=now(),
                    lease_generation=lease_generation+1,lease_until=now()+interval '15 minutes'
                WHERE id=$1 RETURNING lease_generation
            """, job["id"], owner)
            await ProviderRuntimeRepository.reserve_job(connection, job["source"], job["request_reserve"])
            return job["id"], generation

    async def record_base_failure_diagnostic(self, job_id, owner, code, *, generation):
        result = await self.pool.execute("""
            UPDATE gaswise.base_collection_jobs SET last_failure_code=$3,last_failure_at=now()
            WHERE id=$1 AND lease_owner=$2 AND lease_generation=$4 AND lease_until > clock_timestamp()
        """, job_id, owner, code, generation)
        return result == "UPDATE 1"

    async def new_collection_canonical_count(self, job_id, station_keys):
        if not station_keys:
            return 0
        return await self.pool.fetchval("""
            WITH incoming AS (
                SELECT source,station_id,canonical_id
                FROM jsonb_to_recordset($2::jsonb)
                AS x(source text,station_id text,canonical_id text)
            ), started AS (
                SELECT last_started_at FROM gaswise.base_collection_jobs WHERE id=$1
            )
            SELECT count(DISTINCT COALESCE(i.canonical_id,i.source||':'||i.station_id))
            FROM incoming i,started r
            WHERE NOT EXISTS (
                SELECT 1 FROM gaswise.stations old
                WHERE old.seen_at < r.last_started_at AND (
                    (i.canonical_id IS NOT NULL AND old.canonical_id=i.canonical_id)
                    OR (i.canonical_id IS NULL AND old.source=i.source AND old.station_id=i.station_id)
                )
            )
        """, job_id, json.dumps(station_keys))

    async def finish_base_job(self, job_id, owner, delay, error, quotes, stations, info=None, *, generation):
        return await self.finish_collection_attempt(
            job_id, owner, delay, error, quotes, stations, info, generation=generation,
        )

    async def base_job_status(self):
        rows = await self.pool.fetch("""SELECT id,base,source,fuel,next_due,last_success,failures,last_error,quote_count,station_count,mandatory,request_reserve,last_failure_code,last_failure_at,schedule_inherited_from,
            (10*ln(1+population_priority)/ln(10) + 2*GREATEST(0,EXTRACT(EPOCH FROM (now()-next_due))/3600)
             + CASE WHEN last_success IS NULL THEN 30 ELSE 0 END)::float AS priority_score,
            (mandatory AND next_due<=now()) AS mandatory_due FROM gaswise.base_collection_jobs WHERE enabled ORDER BY mandatory DESC,priority_score DESC,base,fuel,source""")
        return [dict(row) for row in rows]

    async def seed_patrol(self, connection, cell, radius, checked_at):
        if radius <= 800:
            return
        size = 3200 if radius > 3200 else 1600 if radius > 1600 else 800
        latitude, longitude = h3.cell_to_latlng(cell)
        centre = Point(lat=latitude, lng=longitude)
        selected = []
        for point in grid_points(centre, radius):
            if all(distance_meters(point, old) > size * 1.5 for old in selected):
                selected.append(point)
            if len(selected) >= 64:
                break
        await connection.executemany("""
            INSERT INTO gaswise.discovery_patrol(source,cell_id,radius_meters,descriptor,last_relevant_at)
            VALUES('maps',$1,$2,$3::jsonb,$4) ON CONFLICT(source,cell_id,radius_meters) DO UPDATE SET
                last_relevant_at=GREATEST(discovery_patrol.last_relevant_at,EXCLUDED.last_relevant_at)
        """, [(h3.latlng_to_cell(point.lat,point.lng,8), size,
               json.dumps(dict(origin=point.model_dump(),radius_meters=size,fuel_type='regular',max_results=20,detail_limit=0)), checked_at)
              for point in selected])

    async def claim_inventory_patrol(self, owner):
        row = await self.pool.fetchrow("""
            UPDATE gaswise.discovery_patrol SET lease_owner=$1,lease_until=now()+interval '2 minutes',
                lease_generation=lease_generation+1
            WHERE (source,cell_id,radius_meters)=(
                SELECT source,cell_id,radius_meters FROM gaswise.discovery_patrol
                WHERE next_due<=now() AND last_relevant_at>now()-interval '90 days' AND (lease_until IS NULL OR lease_until<=now())
                ORDER BY next_due,cell_id LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING source,cell_id,radius_meters,descriptor,lease_generation
        """, owner)
        return dict(row) if row else None

    async def finish_inventory_patrol(self, job, owner, success, *, generation):
        result = await self.pool.execute("""
            UPDATE gaswise.discovery_patrol SET lease_owner=NULL,lease_until=NULL,
                next_due=now()+CASE WHEN $5 THEN interval '24 hours' ELSE interval '15 minutes' END,
                last_success=CASE WHEN $5 THEN now() ELSE last_success END
            WHERE source=$1 AND cell_id=$2 AND radius_meters=$3 AND lease_owner=$4
              AND lease_generation=$6 AND lease_until > clock_timestamp()
        """, job['source'], job['cell_id'], job['radius_meters'], owner, success, generation)
        return result == "UPDATE 1"

    async def inventory_patrol_status(self):
        return dict(await self.pool.fetchrow("""
            SELECT count(*) AS cells,count(*) FILTER(WHERE next_due<=now()) AS due,
                max(last_success) AS last_success FROM gaswise.discovery_patrol WHERE last_relevant_at>now()-interval '90 days'
        """))

    async def cleanup(self):
        # A rollback can repopulate legacy requests after the one-off migration.
        # Discard them on roll-forward without interrupting a live old-image lease.
        await self.pool.execute("DELETE FROM gaswise.warm_queries WHERE lease_until IS NULL OR lease_until<=now()")
        await self.pool.execute("""DELETE FROM gaswise.warm_cells WHERE expires_at<=now()
            AND (lease_until IS NULL OR lease_until<=now())""")
        await self.pool.execute("DELETE FROM gaswise.collection_notifications WHERE created_at < now() - interval '90 days'")
        await self.pool.execute("DELETE FROM gaswise.collection_runs WHERE finished_at < now() - interval '90 days'")
        await self.pool.execute("DELETE FROM gaswise.discovery_patrol WHERE last_relevant_at<now()-interval '90 days' AND (lease_until IS NULL OR lease_until<=now())")
