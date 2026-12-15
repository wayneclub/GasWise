"""Durable demand for coarse public provider cells, never visitor identity or routes."""


import re

from gaswise.modules.acquisition.public.types import DemandCell


class WarmQueries:
    async def observe_warm_query(self, key, source, descriptor, interval, request_cost=1):
        # Never persist unparsed input, including legacy provider request bodies.
        if not re.fullmatch(r"[0-9a-f]{64}", key):
            raise ValueError("Expected a demand key digest")
        cell = DemandCell.model_validate_json(descriptor)
        if sum(value is not None for value in (cell.detail, cell.pages, cell.all_fuels)) != 1:
            raise ValueError("Expected a single provider option")
        if type(request_cost) is not int or cell.request_cost(source) != request_cost:
            raise ValueError("Invalid demand request cost")
        descriptor = cell.model_dump_json(exclude_none=True)
        await self.pool.execute("""
            INSERT INTO gaswise.warm_cells(key,source,descriptor,next_due,request_cost)
            VALUES($1,$2,$3,now()+$4*interval '1 second',$5)
            ON CONFLICT(key) DO UPDATE SET last_requested_at=now(),request_cost=EXCLUDED.request_cost,
                expires_at=now()+interval '14 days',
                next_due=CASE WHEN warm_cells.expires_at<=now()
                    THEN now()+$4*interval '1 second' ELSE warm_cells.next_due END
        """, key, source, descriptor, interval, request_cost)

    async def warming_plan(self, source):
        return dict(await self.pool.fetchrow("""
            SELECT count(*) AS active, COALESCE(sum(request_cost),0)::int AS request_cost
            FROM gaswise.warm_cells WHERE source=$1 AND expires_at>now()
                AND last_requested_at>=now()-interval '24 hours'
        """, source))

    async def claim_warm_query(self, owner, sources):
        row = await self.pool.fetchrow("""
            UPDATE gaswise.warm_cells SET lease_owner=$1,lease_until=now()+interval '5 minutes',
                last_attempt_at=now(),lease_generation=lease_generation+1
            WHERE key=(SELECT key FROM gaswise.warm_cells
                WHERE source=ANY($2::text[]) AND expires_at>now() AND next_due<=now()
                  AND last_requested_at>=now()-interval '24 hours'
                  AND (lease_until IS NULL OR lease_until<=now())
                ORDER BY next_due,created_at,key FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING key,source,descriptor,request_cost,lease_generation
        """, owner, list(sources))
        return dict(row) if row else None

    async def finish_warm_query(self, key, owner, delay, error=None, *, generation):
        result = await self.pool.execute("""
            UPDATE gaswise.warm_cells SET lease_owner=NULL,lease_until=NULL,
                next_due=now()+$3*interval '1 second',last_error=$4,
                last_success_at=CASE WHEN $4::text IS NULL THEN now() ELSE last_success_at END
            WHERE key=$1 AND lease_owner=$2 AND lease_generation=$5 AND lease_until > clock_timestamp()
        """, key, owner, delay, error, generation)
        return result == "UPDATE 1"

    async def warm_query_status(self):
        row = await self.pool.fetchrow("""
            SELECT count(*) FILTER(WHERE expires_at>now()) AS active,
                count(*) FILTER(WHERE expires_at>now() AND last_requested_at>=now()-interval '24 hours') AS hot,
                count(*) FILTER(WHERE expires_at>now() AND next_due<=now()) AS due,
                count(*) FILTER(WHERE expires_at<=now()) AS expired,
                count(*) FILTER(WHERE expires_at>now() AND last_success_at IS NOT NULL) AS warmed
            FROM gaswise.warm_cells
        """)
        return dict(row)
