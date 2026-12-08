from datetime import UTC, datetime
from decimal import Decimal

import pytest

from gaswise.contracts.common import Point, Route
from gaswise.contracts.smart import SmartSearch, SmartStationAdd, SmartStationSearch
from gaswise.contracts.sources import MapsWebPrices, MapsWebStation
from gaswise.services.pricing.smart import SmartService
from tests.support.smart import CountingProvider


class NamedStations:
    calls = 0

    async def prices(self, query):
        self.calls += 1
        assert query.search_text == 'west covina costco gas station'
        assert query.restrict_radius is False
        return MapsWebPrices(stations=[], warnings=[], inventory=[MapsWebStation(
            place_id='west-covina', name='Costco Gasoline', address='123 Test St, West Covina, CA 91790',
            location=Point(lat=34.07, lng=-117.93), distance_meters=12000,
            available_fuel_types=['premium'], open_now=True,
        )])


async def initial(trip_mode='round_trip'):
    service = SmartService(b'test', 'demo', demo=CountingProvider(), maps_web=NamedStations())
    first = await service.search(SmartSearch(origin=Point(lat=34, lng=-118), calculate_routes=True, memberships=["costco"], trip_mode=trip_mode,
        destination=Point(lat=34.05, lng=-117.9) if trip_mode == "on_route" else None))
    return service, first


async def test_named_station_search_does_not_replace_the_original_search():
    service, first = await initial()
    found = await service.search_stations(SmartStationSearch(
        snapshot=first.snapshot, signature=first.signature, text='west covina costco gas station'))
    assert found.candidates[0].place_id == 'west-covina'
    assert first.snapshot.query.origin == Point(lat=34, lng=-118)
    assert service.maps_web.calls == 1


async def test_station_search_checks_signature_before_provider_calls():
    service, first = await initial()
    first.snapshot.query.origin = Point(lat=35, lng=-118)
    with pytest.raises(Exception, match='invalid_snapshot_signature'):
        await service.search_stations(SmartStationSearch(
            snapshot=first.snapshot, signature=first.signature, text='west covina costco gas station'))
    assert service.maps_web.calls == 0


@pytest.mark.parametrize("trip_mode", ["round_trip", "on_route"])
async def test_add_named_station_uses_original_origin_and_preserves_existing_quotes(monkeypatch, trip_mode):
    service, first = await initial(trip_mode)
    candidate = (await service.search_stations(SmartStationSearch(
        snapshot=first.snapshot, signature=first.signature, text='west covina costco gas station'))).candidates[0]
    target = first.snapshot.stations[0].model_copy(update={
        'id': 'named', 'canonical_id': 'google_places:west-covina', 'name': candidate.name,
        'location': candidate.location, 'address': candidate.address, 'open_now': True,
        'price_updated_at': datetime.now(UTC), 'price_per_gallon': Decimal('5.50'),
    })
    target = type(target).model_validate(target.model_dump())
    seen = []

    async def collect(query, vehicle_override=None):
        seen.append(query)
        fresh = first.model_copy(deep=True)
        fresh.snapshot.stations = [target]
        return fresh

    async def route(origin, destination, via=None):
        assert origin == first.snapshot.query.origin
        assert destination == (first.snapshot.query.destination if trip_mode == "on_route" else origin)
        assert via == candidate.location
        return Route(distance_meters=first.snapshot.baseline.distance_meters + 24000,
                     duration_seconds=first.snapshot.baseline.duration_seconds + 1800, source='fixture')

    monkeypatch.setattr(service, 'collect', collect)
    monkeypatch.setattr(service.demo, 'route', route)
    next_result = await service.add_station(SmartStationAdd(
        snapshot=first.snapshot, signature=first.signature, text='west covina costco gas station',
        place_id=candidate.place_id))
    assert seen[0].origin == candidate.location
    assert next_result.snapshot.query.origin == first.snapshot.query.origin
    assert next_result.snapshot.query.radius_meters == first.snapshot.query.radius_meters
    assert len(next_result.snapshot.stations) == len(first.snapshot.stations) + 1
    assert any(row.station.id == 'named' for row in next_result.ranking.results)
    assert next_result.snapshot.expires_at == first.snapshot.expires_at
    service.verify(next_result.snapshot, next_result.signature)
    from gaswise.contracts.search import RankOptions
    from gaswise.contracts.smart import SmartRerank
    without_membership = await service.rerank(SmartRerank(snapshot=next_result.snapshot,
        signature=next_result.signature, options=RankOptions(memberships=[])))
    assert not any(row.station.id == 'named' for row in without_membership.ranking.results)
    assert without_membership.coverage.station_statuses['google_places:west-covina'] == 'membership_required'



async def test_unknown_selection_does_not_collect_station_prices(monkeypatch):
    service, first = await initial()
    async def unexpected(*args):
        raise AssertionError('must not collect an unverified selection')
    monkeypatch.setattr(service, 'collect', unexpected)
    with pytest.raises(Exception, match='station_search_selection_expired'):
        await service.add_station(SmartStationAdd(snapshot=first.snapshot, signature=first.signature,
            text='west covina costco gas station', place_id='injected-place'))


async def test_added_station_without_prices_is_retained_as_unpriced_inventory(monkeypatch):
    service, first = await initial()
    async def collect(query, vehicle_override=None):
        result = first.model_copy(deep=True)
        result.snapshot.stations = []
        return result
    monkeypatch.setattr(service, 'collect', collect)
    result = await service.add_station(SmartStationAdd(snapshot=first.snapshot, signature=first.signature,
        text='west covina costco gas station', place_id='west-covina'))
    assert result.coverage.station_statuses['google_places:west-covina'] == 'no_matching_fuel_price'
    assert [(r.station.id, r.actual_fuel_cost) for r in result.ranking.results] == [(r.station.id, r.actual_fuel_cost) for r in first.ranking.results]


def test_background_refresh_preserves_explicit_prices_without_changing_their_timestamps():
    from gaswise.contracts.search import Search
    from gaswise.contracts.smart import SmartSnapshot
    from gaswise.services.pricing.station_comparison import retain_comparisons
    from tests.support.comparison import quote
    now = datetime.now(UTC)
    station = quote(canonical_id='google_places:west-covina')
    previous = SmartSnapshot(query=Search(origin=Point(lat=34,lng=-118), comparison_station_ids=['google_places:west-covina']),
        stations=[station], source_statuses=[], collected_at=now, expires_at=now)
    refreshed = previous.model_copy(deep=True)
    refreshed.stations = []
    retain_comparisons(previous, refreshed)
    assert refreshed.stations == [station]
    assert refreshed.stations[0].price_updated_at == station.price_updated_at


def test_station_search_http_checks_signature_and_rejects_blank_text():
    from fastapi.testclient import TestClient

    from gaswise.app.settings import Settings
    from gaswise.main import create_app
    with TestClient(create_app(Settings(mode='demo'), CountingProvider())) as client:
        first = client.post('/v1/smart/search', json={'origin': {'lat': 34, 'lng': -118}, 'calculate_routes': True}).json()
        body = {'snapshot': first['snapshot'], 'signature': '0' * 64, 'text': 'west covina costco gas station'}
        assert client.post('/v1/smart/stations/search', json=body).status_code == 409
        body['text'] = '  '
        assert client.post('/v1/smart/stations/search', json=body).status_code == 422
