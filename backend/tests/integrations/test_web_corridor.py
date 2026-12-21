from fastapi.testclient import TestClient

from gaswise.app.settings import Settings
from gaswise.main import create_app
from tests.fixtures.agent_corridor_server import CorridorFixture
from tests.fixtures.agent_route_server import DESTINATION, ORIGIN


def request(**overrides):
    return {
        "origin": ORIGIN.location.model_dump(),
        "destination": DESTINATION.location.model_dump(),
        "trip_mode": "on_route",
        "strategy": "best_value",
        "fuel_type": "premium",
        "payment_type": "credit",
        "mpg": "25",
        "calculate_routes": True,
        "route_limit": 0,
        "estimate_unrouted_routes": True,
        "discover_along_route": True,
    } | overrides


def test_website_job_finds_beyond_origin_and_reranks_without_acquisition():
    fixture = CorridorFixture()
    app = create_app(Settings(api_token="test"), fixture)
    headers = {"Authorization": "Bearer test"}
    with TestClient(app) as client:
        app.state.services.smart.road_geometry = fixture.road_geometry
        started = client.post("/v1/smart/search-jobs/start", json=request(), headers=headers)
        assert started.status_code == 200
        job = started.json()
        terminal = client.post(
            "/v1/smart/search-jobs/poll", json={"job_id": job["job_id"], "after_revision": 0}, headers=headers,
        ).json()
        assert terminal["status"] == "complete", terminal
        result = terminal["result"]
        assert result["snapshot"]["route_discovery"]["scope"] == "sampled_route"
        assert result["snapshot"]["route_discovery"]["windows_checked"] > 1
        assert result["snapshot"]["estimate_unrouted_routes"] is False
        assert result["ranking"]["results"][0]["station"]["id"] == "bend"
        assert result["coverage"]["station_statuses"]["synthetic:bend"] == "routed"
        counts = fixture.geometry_calls, len(fixture.windows), len(fixture.detours)
        assert counts[0] == 1 and counts[2] == 2
        reranked = client.post("/v1/smart/rerank", headers=headers, json={
            "snapshot": result["snapshot"], "signature": result["signature"], "options": {"gallons": "12"},
        })
        assert reranked.status_code == 200, reranked.text
        assert reranked.json()["ranking"]["results"][0]["station"]["id"] == "bend"
        assert (fixture.geometry_calls, len(fixture.windows), len(fixture.detours)) == counts


def test_no_geometry_falls_back_and_nearby_request_does_not_change():
    class Fixture(CorridorFixture):
        async def route(self, origin, destination, via=None):
            if via is None:
                return (await self.road_geometry(origin, destination)).baseline
            return await super().route(origin, destination, via)

    fixture = Fixture()
    app = create_app(Settings(api_token="test"), fixture)
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer test"}
        fallback = client.post("/v1/smart/search", json=request(), headers=headers)
        assert fallback.status_code == 200, fallback.text
        assert fallback.json()["snapshot"]["route_discovery"]["scope"] == "near_origin_fallback"
        nearby = client.post("/v1/smart/search", json=request(
            destination=None, trip_mode="round_trip", discover_along_route=False,
        ), headers=headers)
        assert nearby.status_code == 200, nearby.text
        assert nearby.json()["snapshot"].get("route_discovery") is None
