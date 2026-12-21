import sys

import pytest

mcp = pytest.importorskip("mcp")
stdio_client = pytest.importorskip("mcp.client.stdio").stdio_client


async def test_real_stdio_discovery_call_and_validation():
    params = mcp.StdioServerParameters(
        command=sys.executable, args=["-m", "tests.fixtures.agent_price_server"]
    )
    async with stdio_client(params) as (receive, send), mcp.ClientSession(receive, send) as client:
        await client.initialize()
        tools = (await client.list_tools()).tools
        assert [tool.name for tool in tools] == ["find_gas_prices"]
        assert tools[0].annotations.readOnlyHint is True
        result = await client.call_tool("find_gas_prices", {
            "postal_code": "90012", "fuel_type": "premium", "payment": "credit",
        })
        assert not result.isError
        data = result.structuredContent
        assert data["data_mode"] == "synthetic_fixture"
        assert data["coverage"] == "partial"
        assert [row["price_per_gallon"] for row in data["quotes"]] == ["4.239", "4.379"]
        invalid = await client.call_tool("find_gas_prices", {
            "postal_code": "90012", "fuel_type": "premium", "payment": "credit", "radius_miles": 500,
        })
        assert invalid.isError


async def test_combined_server_accepts_trip_without_asking_for_gallons():
    params = mcp.StdioServerParameters(
        command=sys.executable, args=["-m", "tests.fixtures.agent_route_server"]
    )
    async with stdio_client(params) as (receive, send), mcp.ClientSession(receive, send) as client:
        await client.initialize()
        tools = (await client.list_tools()).tools
        assert {tool.name for tool in tools} == {"find_gas_prices", "compare_gas_stops_on_route"}
        response = await client.call_tool("compare_gas_stops_on_route", {
            "origin": "DTLA", "destination": "San Gabriel", "payment": "credit",
            "fuel_type": "premium", "mpg": "25",
        })
    assert not response.isError
    data = response.structuredContent
    assert data["status"] == "compared"
    assert data["gallons"] == "10"
    assert data["gallons_basis"] == "default_10"
    assert data["data_mode"] == "synthetic_fixture"
    assert data["search_scope"] == "near_origin_not_full_route"


async def test_mcp_can_recommend_a_station_beyond_the_origin_radius():
    params = mcp.StdioServerParameters(
        command=sys.executable, args=["-m", "tests.fixtures.agent_corridor_server"]
    )
    async with stdio_client(params) as (receive, send), mcp.ClientSession(receive, send) as client:
        await client.initialize()
        response = await client.call_tool("compare_gas_stops_on_route", {
            "origin": "DTLA", "destination": "San Gabriel", "payment": "credit",
            "fuel_type": "premium", "mpg": "25",
        })
    assert not response.isError
    data = response.structuredContent
    assert data["search_scope"] == "sampled_driving_route"
    assert data["best_value"]["quote"]["station_name"] == "Simulated Mid-Route Station"
    assert data["route_windows_checked"] > 1
