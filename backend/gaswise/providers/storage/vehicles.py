"""Vehicle catalog cache repository."""
import json


class VehicleRepository:
    def __init__(self, pool):
        self.pool = pool

    async def read_vehicle(self, vehicle_id):
        payload = await self.pool.fetchval(
            """SELECT payload FROM gaswise.vehicle_records
               WHERE vehicle_id=$1 AND source='fueleconomy_gov' AND refresh_after>now()""",
            vehicle_id,
        )
        if isinstance(payload, str):
            payload = json.loads(payload)
        return payload

    async def write_vehicle(self, vehicle, refresh_days=30):
        await self.pool.execute(
            """INSERT INTO gaswise.vehicle_records
                   (vehicle_id,source,model_year,make,model,payload,fetched_at,refresh_after)
               VALUES($1,$2,$3,$4,$5,$6::jsonb,$7,now()+make_interval(days=>$8))
               ON CONFLICT(vehicle_id) DO UPDATE SET
                   source=EXCLUDED.source,model_year=EXCLUDED.model_year,make=EXCLUDED.make,
                   model=EXCLUDED.model,payload=EXCLUDED.payload,fetched_at=EXCLUDED.fetched_at,
                   refresh_after=EXCLUDED.refresh_after,updated_at=now()""",
            vehicle.id,
            vehicle.source,
            vehicle.year,
            vehicle.make,
            vehicle.model,
            json.dumps(vehicle.model_dump(mode="json")),
            vehicle.fetched_at,
            refresh_days,
        )
