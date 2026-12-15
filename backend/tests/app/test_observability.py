import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from gaswise.contracts.common import Point
from gaswise.contracts.smart import SmartSearch
from gaswise.infrastructure.observability import current, logger, measure
from gaswise.main import create_app
from gaswise.services.pricing.smart import SmartService
from tests.support.smart import CountingProvider


@pytest.fixture
def events(monkeypatch):
    output = []
    monkeypatch.setattr(logger, "info", lambda line: output.append(json.loads(line)))
    return output


def test_server_ids_and_private_request(events):
    secret = "VIN-plate-push-endpoint-token-34.123456"
    with TestClient(create_app()) as client:
        ids = [client.get("/healthz", params={"trip": secret}, headers={
            "Authorization": secret, "X-Request-ID": secret,
        }).headers["x-request-id"] for _ in range(2)]
    records = [event for event in events if event["kind"] == "request"]
    assert len(set(ids)) == 2
    assert ids == [record["request_id"] for record in records]
    assert secret not in json.dumps(events)


async def test_log_schema_excludes_payloads_and_exception_text(events):
    secret = "credential-34.1222222"
    with pytest.raises(ValueError), measure("base_collection") as metrics:
        metrics.cache[secret] += 1
        metrics.stages[secret] = 1
        raise ValueError(secret)
    assert events[0]["error"] == "ValueError"
    assert secret not in json.dumps(events)
    assert current.get() is None


async def test_search_context_isolated_across_tasks(events):
    async def search():
        with measure("request") as metrics:
            service = SmartService(b"test", "demo", demo=CountingProvider())
            await service.search(SmartSearch(origin=Point(lat=34, lng=-118), calculate_routes=True))
            assert current.get() is metrics
            return metrics.id

    ids = await asyncio.gather(search(), search())
    assert len(set(ids)) == 2
    assert set(ids) == {event["request_id"] for event in events}
    for event in events:
        assert {"discovery", "ranking", "routes", "total"} <= event["stages_ms"].keys()
    assert current.get() is None
