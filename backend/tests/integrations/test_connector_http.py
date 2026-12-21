from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from gaswise.app.settings import Settings
from gaswise.contracts.common import Point, Route, SourceStatus, Station
from gaswise.contracts.search import (
    Decision,
    RankedStation,
    SearchResult,
)
from gaswise.contracts.smart import SmartResult, SmartSnapshot
from gaswise.main import create_app


def _settings(**overrides) -> Settings:
    defaults = dict(
        api_token="rest-api-token",
        agent_connector_enabled=True,
        agent_connector_token="mcp-connector-token",
        agent_connector_allowed_sources=["waze"],
        mode="prices_only",
        gasbuddy_web_enabled=True,
    )
    return Settings(**(defaults | overrides))


def _mcp_headers(token: str = "mcp-connector-token") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class _FakeLocations:
    def __init__(self, mapping: dict[str, tuple[str, Point]]):
        self.mapping = mapping

    async def search(self, text: str, locale: str | None = None):
        if text not in self.mapping:
            return {"candidates": [], "reason": None, "source": "google_maps_web"}
        label, point = self.mapping[text]
        return {"candidates": [{"id": label, "label": label, "location": point}], "reason": None}


class _FakeSmart:
    def __init__(self, stations: list[Station], statuses: list[SourceStatus], *, mode: str = "prices_only"):
        self.stations = stations
        self.statuses = statuses
        self.mode = mode
        self.calls: list[tuple[object, frozenset[str] | None]] = []
        self.road_geometry = None

    async def search(self, query, *, sources=None):
        self.calls.append((query, sources))
        now = datetime.now(UTC)
        filtered = [s for s in self.stations if sources is None or s.source in sources]
        statuses = [st for st in self.statuses if sources is None or st.source in sources]
        snapshot = SmartSnapshot(
            query=query,
            stations=filtered,
            source_statuses=statuses,
            collected_at=now,
            expires_at=now + timedelta(minutes=10),
            baseline=Route(distance_meters=5000, duration_seconds=600, source="google_maps_web_directions")
            if query.calculate_routes else None,
        )
        ranking = None
        if query.calculate_routes:
            rows = []
            for idx, st in enumerate(filtered):
                route = Route(
                    distance_meters=5200 + idx * 300,
                    duration_seconds=630 + idx * 30,
                    source="google_maps_web_directions",
                )
                rows.append(
                    RankedStation(
                        station=st,
                        route=route,
                        detour_miles=Decimal("0.2"),
                        extra_travel_minutes=Decimal(str(1 + idx)),
                        stop_minutes=Decimal("5"),
                        purchase_cost=st.price_per_gallon * query.gallons,
                        detour_fuel_gallons=Decimal("0.01"),
                        detour_fuel_cost=Decimal("0.05"),
                        actual_fuel_cost=st.price_per_gallon * query.gallons + Decimal("0.05"),
                        time_cost=Decimal("0.25") * (idx + 1),
                        generalized_trip_cost=st.price_per_gallon * query.gallons + Decimal("0.30") * (idx + 1),
                        mpg_used=Decimal("25"),
                        fuel_consumption_basis="user_mpg_estimate",
                        price_age_minutes=1,
                        freshness="fresh",
                        price_comparison=None,
                        break_even=None,
                    )
                )
            rows.sort(key=lambda r: r.generalized_trip_cost)
            fastest = min(rows, key=lambda r: r.extra_travel_minutes)
            ranking = SearchResult(
                mode=self.mode,
                generated_at=now,
                strategy=query.strategy,
                baseline_route=snapshot.baseline,
                warnings=[],
                excluded_count=0,
                results=rows,
                leaderboards={"best_value": rows, "fastest_stop": [fastest]},
                recommendations={},
                decision=Decision(status="robust", recommended_station_id=rows[0].station.id, reason="ok"),
            )
        return SmartResult(snapshot=snapshot, signature="sig", ranking=ranking, upstream_calls={})


def test_connector_disabled_by_default_and_rejects_api_token():
    app = create_app(Settings(api_token="rest-api-token"))
    with TestClient(app) as client:
        res = client.post("/v1/connector/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert res.status_code == 503
        assert res.json()["detail"] == "agent_connector_disabled"

    app_no_token = create_app(_settings(agent_connector_token=""))
    with TestClient(app_no_token) as client:
        res = client.post("/v1/connector/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert res.status_code == 503
        assert res.json()["detail"] == "agent_connector_not_configured"

    app_enabled = create_app(_settings())
    with TestClient(app_enabled) as client:
        unauth = client.post("/v1/connector/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert unauth.status_code == 401
        wrong = client.post(
            "/v1/connector/mcp",
            headers=_mcp_headers("rest-api-token"),
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert wrong.status_code == 403


def test_connector_mcp_initialize_tools_and_demo_isolation():
    app = create_app(_settings(mode="demo"))
    with TestClient(app) as client:
        init = client.post(
            "/v1/connector/mcp",
            headers=_mcp_headers(),
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert init.status_code == 200
        assert init.json()["result"]["serverInfo"]["name"] == "GasWise"

        notif = client.post(
            "/v1/connector/mcp",
            headers=_mcp_headers(),
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        assert notif.status_code == 202

        tools = client.post(
            "/v1/connector/mcp",
            headers=_mcp_headers(),
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        )
        assert [t["name"] for t in tools.json()["result"]["tools"]] == [
            "find_gas_prices",
            "compare_gas_stops_on_route",
        ]

        # Demo mode never leaks synthetic quotes as live connector data.
        demo_call = client.post(
            "/v1/connector/mcp",
            headers=_mcp_headers(),
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "find_gas_prices",
                    "arguments": {"postal_code": "90012", "fuel_type": "premium", "payment": "credit"},
                },
            },
        )
        assert demo_call.status_code == 200
        data = demo_call.json()["result"]["structuredContent"]
        assert data["data_mode"] == "live"
        assert data["coverage"] == "unavailable"
        assert data["result"] == "not_checked"


def test_connector_live_allowlist_and_route_tools():
    now = datetime.now(UTC)
    origin = Point(lat=34.0522, lng=-118.2437)
    dest = Point(lat=34.0961, lng=-118.1058)
    stations = [
        Station(
            id="w1",
            name="Allowed Waze",
            location=origin,
            price_per_gallon=Decimal("4.89"),
            fuel_type="premium",
            payment_type="credit",
            source="waze",
            price_updated_at=now,
            fetched_at=now,
        ),
        Station(
            id="g1",
            name="Blocked GasBuddy",
            location=origin,
            price_per_gallon=Decimal("4.19"),
            fuel_type="premium",
            payment_type="credit",
            source="gasbuddy",
            price_updated_at=now,
            fetched_at=now,
        ),
    ]
    statuses = [
        SourceStatus(source="waze", status="ok", quote_count=1),
        SourceStatus(source="gasbuddy", status="ok", quote_count=1),
    ]
    app = create_app(_settings(agent_connector_allowed_sources=["waze"]))
    with TestClient(app) as client:
        app.state.services.locations = _FakeLocations({"90012": ("90012", origin), "DTLA": ("DTLA", origin), "San Gabriel": ("San Gabriel", dest)})
        fake_smart = _FakeSmart(stations, statuses)
        app.state.services.smart = fake_smart

        prices_res = client.post(
            "/v1/connector/mcp",
            headers=_mcp_headers(),
            json={
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": "find_gas_prices",
                    "arguments": {"postal_code": "90012", "fuel_type": "premium", "payment": "credit"},
                },
            },
        )
        assert prices_res.status_code == 200
        body = prices_res.json()["result"]["structuredContent"]
        assert body["coverage"] == "available"
        assert body["result"] == "matches"
        assert [q["station_id"] for q in body["quotes"]] == ["waze:w1"]
        assert fake_smart.calls[0][1] == frozenset({"waze"})

        trip_res = client.post(
            "/v1/connector/mcp",
            headers=_mcp_headers(),
            json={
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "compare_gas_stops_on_route",
                    "arguments": {
                        "origin": "DTLA",
                        "destination": "San Gabriel",
                        "payment": "credit",
                        "fuel_type": "premium",
                        "mpg": "25",
                    },
                },
            },
        )
        assert trip_res.status_code == 200
        assert not trip_res.json()["result"].get("isError"), trip_res.json()
        trip = trip_res.json()["result"]["structuredContent"]
        assert trip["status"] == "compared"
        assert trip["gallons_basis"] == "default_10"
        assert trip["best_value"]["quote"]["station_id"] == "w1"
        assert fake_smart.calls[1][1] == frozenset({"waze"})

        invalid = client.post(
            "/v1/connector/mcp",
            headers=_mcp_headers(),
            json={
                "jsonrpc": "2.0",
                "id": 12,
                "method": "tools/call",
                "params": {"name": "find_gas_prices", "arguments": {"postal_code": "bad"}},
            },
        )
        assert invalid.status_code == 200
        assert invalid.json()["result"]["isError"] is True
