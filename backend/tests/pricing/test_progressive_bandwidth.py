import asyncio

from gaswise.contracts.common import Point
from gaswise.contracts.smart import SmartSearch
from gaswise.services.pricing.smart import SmartService
from tests.support.smart import CountingProvider


async def test_poll_does_not_retransmit_a_snapshot_the_browser_already_has():
    service = SmartService(b'test', 'demo', demo=CountingProvider())
    job = await service.start_progressive_search(SmartSearch(origin=Point(lat=34,lng=-118), calculate_routes=True))
    await asyncio.gather(*service.progressive_tasks)
    state = await service.poll_progressive_search(job.job_id)
    service.progressive_jobs[job.job_id]['status'] = 'partial'
    response = await service.progressive.poll(job.job_id, after_revision=state.revision, wait_seconds=0)
    assert response.status == 'partial'
    assert response.result is None
    assert len(response.model_dump_json()) < 1024
    await service.close()


async def test_poll_waits_for_a_revision_instead_of_spinning_and_wakes_immediately():
    service = SmartService(b'test', 'demo', demo=CountingProvider())
    job = await service.start_progressive_search(SmartSearch(origin=Point(lat=34,lng=-118), calculate_routes=True))
    state = await service.progressive.poll(job.job_id, after_revision=0, wait_seconds=1)
    assert state.revision == 1
    assert state.result is not None
    await service.close()


def test_http_terminal_cursor_keeps_the_result_for_existing_clients():
    from fastapi.testclient import TestClient

    from gaswise.app.settings import Settings
    from gaswise.main import create_app
    with TestClient(create_app(Settings(mode='demo'), CountingProvider())) as client:
        job = client.post('/v1/smart/search-jobs/start', json={'origin': {'lat':34,'lng':-118}, 'calculate_routes':True}).json()
        first = client.post('/v1/smart/search-jobs/poll', json={'job_id':job['job_id'], 'after_revision':0})
        repeated = client.post('/v1/smart/search-jobs/poll', json={'job_id':job['job_id'], 'after_revision':first.json()['revision']})
        assert repeated.json()['status'] == 'complete'
        assert repeated.json()['result'] is not None
