from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from gaswise.contracts.common import Point
from gaswise.contracts.search import Search
from gaswise.domain.ports import ProviderError
from gaswise.services.pricing.source_merge import Collection, lookup_missing_addresses

ORIGIN = Point(lat=34.0, lng=-118.0)
ADDRESS = "1 Main St, Los Angeles, CA 90001"


def quote(address, price, age=10):
    return SimpleNamespace(location=None, address=address, postal_code=address[-5:], price_per_gallon=price,
                           price_updated_at=datetime.now(UTC) - timedelta(minutes=age))


class Service:
    def __init__(self, located=None, error=None):
        self.located, self.error, self.lookups = located, error, []
        self.maps_web = SimpleNamespace(prices=self.prices)
        self.gate = self

    async def prices(self, lookup):
        self.lookups.append(lookup.search_text)
        if self.error:
            raise ProviderError(self.error)
        return self.located

    async def cached(self, key, operation, seconds, refresh):
        return await operation(), False


def run(service, quotes, limit=1):
    c = Collection(search=Search(origin=ORIGIN), calls={})
    inventory, stations = {}, {}
    query = SimpleNamespace(station_lookup_limit=limit, force_refresh=False)
    raw = SimpleNamespace(prices=quotes)
    return c, inventory, stations, lookup_missing_addresses(service, c, raw, query, inventory, stations)


@pytest.mark.asyncio
async def test_address_lookup_adds_the_matched_place_and_its_quotes_within_budget():
    place = SimpleNamespace(place_id="p1", address=ADDRESS, location=ORIGIN)
    quote_at_place = SimpleNamespace(canonical_id="google_places:p1", source="google_maps_web", id="q", payment_type="credit")
    other = SimpleNamespace(canonical_id="google_places:p2", source="google_maps_web", id="r", payment_type="credit")
    service = Service(SimpleNamespace(inventory=[place], stations=[quote_at_place, other]))
    c, inventory, stations, pending = run(service, [quote("2 Oak Ave, Los Angeles, CA 90002", 5.1), quote(ADDRESS, 4.9),
                                                    quote("3 Old Rd, Los Angeles, CA 90003", 4.0, age=10**6)])
    await pending
    assert service.lookups == ["gas station " + ADDRESS]  # cheapest fresh quote first, budget of one
    assert inventory == {"p1": place}
    assert list(stations.values()) == [quote_at_place]
    assert c.calls == {"google_maps_web_station_lookup": 1, "_cache_hits": 0}


@pytest.mark.asyncio
async def test_address_lookup_stops_at_the_first_provider_error():
    service = Service(error="rate_limited")
    c, inventory, _, pending = run(service, [quote(ADDRESS, 4.9), quote("2 Oak Ave, Los Angeles, CA 90002", 5.1)], limit=2)
    await pending
    assert len(service.lookups) == 1 and not inventory
    assert c.warnings == ["Station address lookup stopped: rate_limited"]
