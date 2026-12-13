"""Pins SmartService search + rerank output against the demo fixture provider (no network)."""

from gaswise.contracts.common import Point
from gaswise.contracts.search import RankOptions
from gaswise.contracts.smart import SmartRerank, SmartSearch
from gaswise.services.pricing.smart import SmartService
from tests.golden.support import assert_golden
from tests.support.smart import CountingProvider


async def test_smart_search_and_rerank_golden():
    provider = CountingProvider()
    service = SmartService(b"golden", "demo", demo=provider)
    first = await service.search(SmartSearch(origin=Point(lat=34, lng=-118), calculate_routes=True))
    changed = await service.rerank(
        SmartRerank(
            snapshot=first.snapshot,
            signature=first.signature,
            options=RankOptions(strategy="best_value", time_value_per_hour="60", payment_type="cash_or_credit"),
        )
    )
    assert_golden("smart_search", first, volatile=True)
    assert_golden("smart_rerank", changed, volatile=True)
    assert_golden("smart_upstream_counts", {"searches": provider.searches, "routes": provider.routes})
