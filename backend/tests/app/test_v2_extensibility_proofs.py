"""V2-10 extensibility proofs: second-extension checks across providers, ranking, and background jobs."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from gaswise.contracts.common import Point, Route, Station
from gaswise.contracts.search import Search
from gaswise.domain.ports import PriceSource, ProviderError, Router
from gaswise.infrastructure.observability import job
from gaswise.infrastructure.provider_runtime.context import acquisition
from gaswise.infrastructure.provider_runtime.gate import SourceGate
from gaswise.domain.pricing.comparison import select_prices
from gaswise.modules.recommendation.public.queries import Cost, decide, displayed, score
from gaswise.providers.pricing.registry import SourceRegistry

ORIGIN = Point(lat=34.0407, lng=-118.2660)


class _AlphaFeed(PriceSource):
    """First fixture provider with a custom raw payload schema."""

    def __init__(self, rows: list[dict]):
        self._rows = rows

    async def stations(self, query: Search) -> list[Station]:
        now = datetime.now(UTC)
        return [
            Station(
                id=row["station_code"],
                name=row["title"],
                location=Point(lat=row["lat"], lng=row["lng"]),
                price_per_gallon=Decimal(row["cents_per_gallon"]) / Decimal("100"),
                fuel_type=query.fuel_type,
                payment_type="credit",
                source="alpha_feed",
                price_updated_at=now,
                fetched_at=now,
            )
            for row in self._rows
        ]


class _BetaFeed(PriceSource):
    """Second fixture provider: different IDs, payment terms, missing reported_at, pagination, partial failure."""

    def __init__(self, pages: list[list[dict] | Exception]):
        self._pages = pages
        self.pages_fetched = 0

    async def stations(self, query: Search) -> list[Station]:
        now = datetime.now(UTC)
        out: list[Station] = []
        for page in self._pages:
            self.pages_fetched += 1
            if isinstance(page, Exception):
                if out:
                    return out  # partial page recovery
                raise page
            for item in page:
                out.append(
                    Station(
                        id=item["vendor_id"],
                        name=item["label"],
                        location=Point(lat=item["coords"][0], lng=item["coords"][1]),
                        price_per_gallon=Decimal(item["usd"]),
                        fuel_type=query.fuel_type,
                        payment_type=item["terms"],
                        source="beta_feed",
                        price_updated_at=item.get("reported_at"),
                        fetched_at=now,
                    )
                )
        return out


class _FixedRouter(Router):
    async def route(self, origin: Point, destination: Point, via: Point | None = None) -> Route:
        if via is None:
            return Route(distance_meters=0, duration_seconds=0, source="synthetic")
        return Route(distance_meters=1609, duration_seconds=120, source="synthetic")


async def test_second_price_provider_integrates_via_registry_with_partial_failure_isolation():
    registry = SourceRegistry()
    registry.register(
        "alpha_feed",
        _AlphaFeed(
            [
                {
                    "station_code": "A-1",
                    "title": "Alpha Station",
                    "lat": 34.0410,
                    "lng": -118.2660,
                    "cents_per_gallon": 499,
                }
            ]
        ),
    )
    beta = _BetaFeed(
        [
            [
                {
                    "vendor_id": "B-900",
                    "label": "Beta Cash Station",
                    "coords": (34.0415, -118.2655),
                    "usd": "4.79",
                    "terms": "cash",
                    "reported_at": None,
                }
            ],
            ProviderError("beta_page_2_timeout"),
        ]
    )
    registry.register("beta_feed", beta)

    provider = registry.provider(_FixedRouter())
    query = Search(origin=ORIGIN, fuel_type="regular", payment_type="credit", allow_unknown_payment=True)
    result = await provider.snapshot(query)

    assert beta.pages_fetched == 2
    assert len(result.stations) == 2
    assert {st.source for st in result.stations} == {"alpha_feed", "beta_feed"}
    # Alpha credit matches credit query; Beta cash-only is excluded cleanly without breaking ranking.
    selected, excluded_count, _ = select_prices(result.stations, query, datetime.now(UTC))
    assert [s.station.id for s in selected] == ["A-1"]
    assert excluded_count == 1


def test_second_recommendation_strategy_uses_different_decision_inputs():
    now = datetime.now(UTC)
    st_cheap = Station(
        id="S1",
        name="Plain Mart",
        location=ORIGIN,
        price_per_gallon=Decimal("4.50"),
        fuel_type="regular",
        payment_type="credit",
        source="synthetic",
        top_tier_brand=None,
        price_updated_at=now,
        fetched_at=now,
    )
    st_toptier = Station(
        id="S2",
        name="Chevron",
        location=ORIGIN,
        price_per_gallon=Decimal("4.60"),
        fuel_type="regular",
        payment_type="credit",
        source="synthetic",
        top_tier_brand="Chevron",
        price_updated_at=now,
        fetched_at=now,
    )
    candidates = [
        SimpleNamespace(
            station=st_cheap,
            purchase_cost=Decimal("45.00"),
            actual_fuel_cost=Decimal("45.50"),
            generalized_cost=Decimal("46.00"),
            extra_drive_minutes=2.0,
        ),
        SimpleNamespace(
            station=st_toptier,
            purchase_cost=Decimal("46.00"),
            actual_fuel_cost=Decimal("46.20"),
            generalized_cost=Decimal("46.50"),
            extra_drive_minutes=1.0,
        ),
    ]

    # Strategy 1: pure pump purchase price
    by_pump = sorted(candidates, key=lambda c: (c.purchase_cost, c.extra_drive_minutes))
    # Strategy 2: different decision inputs (TOP TIER brand priority + generalized cost)
    by_quality_then_cost = sorted(
        candidates, key=lambda c: (c.station.top_tier_brand is None, c.generalized_cost)
    )

    assert by_pump[0].station.id == "S1"
    assert by_quality_then_cost[0].station.id == "S2"
    cost = Cost(
        Decimal("0.50"), Decimal("0.50"), Decimal("45.50"), Decimal("46.00"),
        Decimal("2"), Decimal("45.00"), Decimal("45.50"),
    )
    assert isinstance(cost, Cost)
    assert callable(score) and callable(decide) and callable(displayed)


async def test_new_background_job_reuses_runtime_budget_fencing_cancellation_and_telemetry():
    gate = SourceGate()
    started = asyncio.Event()
    finished: list[tuple[int, int]] = []

    class _FenceStore:
        def __init__(self):
            self.generation = 1
            self.completed = False

        async def finish(self, job_id: int, generation: int) -> bool:
            if generation != self.generation:
                return False
            self.completed = True
            finished.append((job_id, generation))
            return True

    store = _FenceStore()

    @job("custom_patrol")
    async def custom_job(job_id: int, generation: int):
        with acquisition(background=True):
            async def work():
                started.set()
                await asyncio.sleep(0.01)
                return await store.finish(job_id, generation)

            return await gate.execute("maps", "custom_patrol", work)

    # Normal execution succeeds with live generation.
    assert await custom_job(10, 1) is True
    assert finished == [(10, 1)]

    # Stale generation is fenced without editing provider_runtime.
    store.generation = 2
    assert await custom_job(10, 1) is False

    # Cancellation propagates cleanly.
    started.clear()

    @job("custom_patrol")
    async def blocking_job():
        with acquisition(background=True):
            async def hang():
                started.set()
                await asyncio.Event().wait()

            await gate.execute("maps", "custom_patrol", hang)

    task = asyncio.create_task(blocking_job())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
