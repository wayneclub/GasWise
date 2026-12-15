"""Coordinate public observations without splitting the live-lease transaction."""
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime

from gaswise.domain.pricing.alerts import purchase_condition_key
from gaswise.domain.pricing.cache_policy import prune_quotes, public_quotes, quote_expiry

from .acquisition import AcquisitionRepository
from .inventory import StationInventory, station_attributes, station_metadata
from .pricing import PricingRepository
from .provider_runtime import ProviderRuntimeRepository
from .unit_of_work import UnitOfWork


@dataclass(frozen=True)
class Ingestion:
    uow: UnitOfWork
    runtime: ProviderRuntimeRepository
    stations: StationInventory
    acquisition: AcquisitionRepository
    pricing: PricingRepository

    async def save(self, key, source, owner, payload, fresh_seconds):
        pruned = prune_quotes(payload)
        async with self.uow.transaction() as connection:
            saved = await self.runtime.save_response(connection, key, owner, pruned, fresh_seconds)
            if saved:
                await self._remember_inventory(connection, source, payload, saved)
                await self._observe(connection, public_quotes(pruned))
            return saved

    async def _remember_inventory(self, connection, source, payload, checked_at):
        await self.stations.remember_inventory(connection, source, payload, checked_at)
        if isinstance(payload, dict) and payload.get("survey_cell") and payload.get("candidate_count", 0) >= 15:
            await self.acquisition.seed_patrol(
                connection, payload["survey_cell"], payload["survey_radius_meters"], checked_at
            )

    async def seed_station_inventory(self):
        # Use the original fetch timestamp so seeding cannot extend station freshness.
        async with self.uow.transaction() as connection:
            for row in await self.runtime.inventory_seed_rows(connection):
                await self._remember_inventory(connection, row["source"], json.loads(row["payload"]), row["fetched_at"])

    async def observe(self, stations):
        async with self.uow.transaction() as connection:
            await self._observe(connection, [station.model_dump(mode="json") for station in stations])

    async def _observe(self, connection, quotes):
        now = datetime.now(UTC)
        stations, prices, history = [], [], []
        for quote in quotes:
            source = quote.get("source", "unknown")
            station_id = str(quote["id"])
            metadata = station_metadata(quote)
            fetched = datetime.fromisoformat(quote["fetched_at"].replace("Z", "+00:00"))
            if fetched.tzinfo is None:
                fetched = fetched.replace(tzinfo=UTC)
            stations.append((source, station_id, quote.get("canonical_id"), json.dumps(metadata), fetched))
            expires = quote_expiry(quote)
            if expires is None or expires <= now:
                continue
            reported = datetime.fromisoformat(quote["price_updated_at"].replace("Z", "+00:00")) if quote.get("price_updated_at") else None
            condition = purchase_condition_key(
                quote.get("membership_required"), quote.get("octane"),
                quote.get("currency"), quote.get("unit"),
            )
            # Exclude retrieval time from identity: duplicate searches must not
            # look like new price reports. Unknown-time observations get daily buckets.
            identity = (source, station_id, quote["fuel_type"], quote["payment_type"],
                        condition, str(quote["price_per_gallon"]),
                        reported.isoformat() if reported else fetched.date().isoformat())
            observation = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
            attributes = station_attributes(quote)
            history.append((observation, source, station_id, quote.get("canonical_id"),
                            quote["fuel_type"], quote["payment_type"], condition,
                            quote["price_per_gallon"], reported, fetched, json.dumps(attributes)))
            prices.append((source, station_id, quote["fuel_type"], quote["payment_type"], condition,
                           json.dumps(quote), reported, fetched, expires))
        # Pipeline batches instead of making two network round-trips per quote.
        await self.stations.upsert_stations(connection, stations)
        await self.pricing.write_observations(connection, prices, history)
