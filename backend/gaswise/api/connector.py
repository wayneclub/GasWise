"""Off-by-default Streamable HTTP MCP endpoint for the read-only Agent Connector."""

import json
import secrets
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import ValidationError

from gaswise.api.dependencies import get_operations, get_services, get_settings
from gaswise.api.operations import OperationRunner
from gaswise.app.runtime import Services
from gaswise.app.settings import Settings
from gaswise.integrations.agent_prices import PriceAnswer, PriceQuery
from gaswise.integrations.agent_route import TripAnswer, TripQuery
from gaswise.integrations.live import GuardedConnector

router = APIRouter()

PROTOCOL_VERSION = "2025-03-26"

TOOLS = [
    {
        "name": "find_gas_prices",
        "description": (
            "Find observed USD/US gallon pump quotes for an exact grade and cash/card basis. "
            "Order by pump price, not detour cost. Report unavailable or partial data as such."
        ),
        "inputSchema": PriceQuery.model_json_schema(),
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    },
    {
        "name": "compare_gas_stops_on_route",
        "description": (
            "Compare verified prices and detours via gas stations for a trip. "
            "Report search_scope and partial coverage; omit gallons for 10 gal."
        ),
        "inputSchema": TripQuery.model_json_schema(),
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    },
]


def authorize_connector(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    if not settings.agent_connector_enabled:
        raise HTTPException(503, "agent_connector_disabled")
    expected = settings.agent_connector_token.get_secret_value()
    if not expected:
        raise HTTPException(503, "agent_connector_not_configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "connector_unauthorized")
    provided = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(provided.encode(), expected.encode()):
        raise HTTPException(403, "connector_forbidden")


def _rpc_ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


@router.post("/v1/connector/mcp", dependencies=[Depends(authorize_connector)])
async def connector_mcp(
    request: Request,
    services: Services = Depends(get_services),
    settings: Settings = Depends(get_settings),
    operations: OperationRunner = Depends(get_operations),
):
    try:
        payload = await request.json()
    except Exception:
        return _rpc_error(None, -32700, "Parse error")

    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or "method" not in payload:
        return _rpc_error(payload.get("id") if isinstance(payload, dict) else None, -32600, "Invalid Request")

    req_id = payload.get("id")
    method = payload["method"]
    params = payload.get("params") or {}

    if method == "notifications/initialized" and req_id is None:
        return Response(status_code=202)

    if method == "initialize":
        return _rpc_ok(req_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "GasWise", "version": "0.5.0"},
        })

    if method == "tools/list":
        return _rpc_ok(req_id, {"tools": TOOLS})

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        connector = GuardedConnector(services, settings, operations)
        try:
            if name == "find_gas_prices":
                parsed: PriceQuery | TripQuery = PriceQuery.model_validate(arguments)
            elif name == "compare_gas_stops_on_route":
                parsed = TripQuery.model_validate(arguments)
            else:
                return _rpc_error(req_id, -32602, f"Unknown tool: {name}")
        except ValidationError as exc:
            return _rpc_ok(req_id, {
                "content": [{"type": "text", "text": str(exc)}],
                "isError": True,
            })

        if isinstance(parsed, PriceQuery):
            answer: PriceAnswer | TripAnswer = await connector.find_gas_prices(parsed)
        else:
            answer = await connector.compare_gas_stops_on_route(parsed)

        structured = answer.model_dump(mode="json")
        return _rpc_ok(req_id, {
            "content": [{"type": "text", "text": json.dumps(structured)}],
            "structuredContent": structured,
            "isError": False,
        })

    return _rpc_error(req_id, -32601, f"Method not found: {method}")
