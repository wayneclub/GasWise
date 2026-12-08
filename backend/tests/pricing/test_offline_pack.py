from gaswise.contracts.common import Point
from gaswise.contracts.smart import SmartOfflineRequest, SmartSearch
from gaswise.services.pricing.smart import SmartService
from tests.support.smart import CountingProvider


async def test_offline_pack_has_server_rankings_index_and_no_private_trip_or_network_calls():
    provider=CountingProvider()
    service=SmartService(b'test','demo',demo=provider)
    result=await service.search(SmartSearch(origin=Point(lat=34,lng=-118),calculate_routes=True))
    before=(provider.searches,provider.routes)
    pack=await service.offline_pack(SmartOfflineRequest(snapshot=result.snapshot,signature=result.signature))
    assert (provider.searches,provider.routes)==before
    assert pack.index['chev']
    chevron=next(st for st in pack.stations if st.name=='Chevron')
    assert chevron.total_cost is not None
    assert chevron.additional_cost_vs_cheapest is not None
    assert 'origin' not in pack.model_dump()
    assert 'signature' not in pack.model_dump()
    assert 'destination' not in pack.model_dump()
    assert pack.expires_at > pack.generated_at
    assert [st.name for st in pack.stations][:len(result.ranking.results)] == [r.station.name for r in result.ranking.results]
    assert result.ranking.comparison_orderings['cost'][0] == 'fixture:Arco'
    await service.close()
