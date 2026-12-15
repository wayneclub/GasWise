"""Compatibility facade over storage repositories sharing one PostgreSQL pool."""

import asyncpg
from pydantic import SecretStr

from gaswise.infrastructure.observability import MeasuredPool

from .acquisition import AcquisitionRepository
from .alerts import AlertRepository
from .ingestion import Ingestion
from .inventory import StationInventory, station_attributes, station_checked_at, station_metadata
from .migrations import MigrationError, migrate
from .pricing import PricingRepository
from .provider_runtime import ProviderRuntimeRepository
from .security import SecurityRepository
from .unit_of_work import UnitOfWork
from .vehicles import VehicleRepository

__all__ = ["PostgresPricingCache", "station_attributes", "station_checked_at", "station_metadata"]


class PostgresPricingCache:
    def __init__(self, pool):
        self.pool = pool
        self.stations = StationInventory(pool)
        self.pricing = PricingRepository(pool)
        self.runtime = ProviderRuntimeRepository(pool)
        self.acquisition = AcquisitionRepository(pool)
        self.vehicles = VehicleRepository(pool)
        self.alerts = AlertRepository(pool)
        self.security = SecurityRepository(pool)
        self.ingestion = Ingestion(UnitOfWork(pool), self.runtime, self.stations, self.acquisition, self.pricing)

        # Explicit bound aliases retain signatures for legacy consumers.
        self.nearby_inventory = self.stations.nearby_inventory
        self.mappings = self.stations.mappings
        self.price_history = self.pricing.price_history
        self.payment_history = self.pricing.payment_history
        self.read = self.runtime.read
        self.claim = self.runtime.claim
        self.fail = self.runtime.fail
        self.renew = self.runtime.renew
        self.release = self.runtime.release
        self.configure_background_pacing = self.runtime.configure_background_pacing
        self.configure_daily_ramp = self.runtime.configure_daily_ramp
        self.disable_daily_ramp = self.runtime.disable_daily_ramp
        self.budget_state = self.runtime.budget_state
        self.consume = self.runtime.consume
        self.cooldown = self.runtime.cooldown
        self.configure_base_jobs = self.acquisition.configure_base_jobs
        self.batch_progress = self.acquisition.batch_progress
        self.base_jobs_pending = self.acquisition.base_jobs_pending
        self.claim_base_job = self.acquisition.claim_base_job
        self.record_base_failure_diagnostic = self.acquisition.record_base_failure_diagnostic
        self.new_collection_canonical_count = self.acquisition.new_collection_canonical_count
        self.finish_base_job = self.acquisition.finish_base_job
        self.base_job_status = self.acquisition.base_job_status
        self.claim_inventory_patrol = self.acquisition.claim_inventory_patrol
        self.finish_inventory_patrol = self.acquisition.finish_inventory_patrol
        self.inventory_patrol_status = self.acquisition.inventory_patrol_status
        self.observe_warm_query = self.acquisition.observe_warm_query
        self.warming_plan = self.acquisition.warming_plan
        self.claim_warm_query = self.acquisition.claim_warm_query
        self.finish_warm_query = self.acquisition.finish_warm_query
        self.warm_query_status = self.acquisition.warm_query_status
        self.hotspot_targets = self.acquisition.hotspot_targets
        self.sync_hotspot_jobs = self.acquisition.sync_hotspot_jobs
        self.hotspot_job = self.acquisition.hotspot_job
        self.hotspot_covered = self.acquisition.hotspot_covered
        self.hotspot_status = self.acquisition.hotspot_status
        self.finish_collection_attempt = self.acquisition.finish_collection_attempt
        self.collection_report = self.acquisition.collection_report
        self.queue_collection_summaries = self.acquisition.queue_collection_summaries
        self.claim_collection_notice = self.acquisition.claim_collection_notice
        self.finish_collection_notice = self.acquisition.finish_collection_notice
        self.collection_run = self.acquisition.collection_run
        self.read_vehicle = self.vehicles.read_vehicle
        self.write_vehicle = self.vehicles.write_vehicle
        self.create_alert_installation = self.alerts.create_alert_installation
        self.set_alert_watch = self.alerts.set_alert_watch
        self.claim_alert_candidate = self.alerts.claim_alert_candidate
        self.finish_alert_candidate = self.alerts.finish_alert_candidate
        self.alert_inbox = self.alerts.alert_inbox
        self.release_alert_candidate = self.alerts.release_alert_candidate
        self.update_alert_need = self.alerts.update_alert_need
        self.queue_alert_test = self.alerts.queue_alert_test
        self.disable_alert_installation = self.alerts.disable_alert_installation
        self.claim_alert_notice = self.alerts.claim_alert_notice
        self.finish_alert_notice = self.alerts.finish_alert_notice
        self.snapshot_signing_key = self.security.snapshot_signing_key
        self.save = self.ingestion.save
        self.seed_station_inventory = self.ingestion.seed_station_inventory
        self.observe = self.ingestion.observe
        self._observe = self.ingestion._observe

    @classmethod
    async def connect(cls, dsn, min_size: int = 2, max_size: int = 10):
        dsn = SecretStr(dsn)
        pool = None
        try:
            pool = await asyncpg.create_pool(
                dsn.get_secret_value(),
                min_size=min_size,
                max_size=max_size,
                timeout=10,
                command_timeout=10,
            )
            await migrate(pool)
        except BaseException as exc:
            if pool is not None:
                await pool.close()
            if isinstance(exc, MigrationError) or not isinstance(exc, Exception):
                raise
            raise RuntimeError("Shared pricing PostgreSQL startup failed; check private configuration") from None
        return cls(MeasuredPool(pool))

    async def cleanup(self):
        # Independent retention statements keep their original per-statement commits.
        await self.acquisition.cleanup()
        await self.alerts.cleanup()
        await self.pricing.cleanup()
        await self.stations.cleanup()
        await self.runtime.cleanup()

    async def close(self):
        await self.pool.close()
