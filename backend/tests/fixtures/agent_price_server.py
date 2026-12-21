"""Synthetic STDIO entry point. No settings, credentials, filesystem store or HTTP calls."""

from datetime import UTC, datetime, timedelta

from gaswise.contracts.common import Point, SourceStatus, Station
from gaswise.contracts.search import Search
from gaswise.contracts.smart import SmartResult, SmartSnapshot
from gaswise.integrations.agent_prices import PriceAnswer, PriceQuery, project_exact_prices

NOW = datetime(2026, 12, 21, 18, 35, tzinfo=UTC)
ORIGIN = Point(lat=34.05, lng=-118.24)
PRIMARY = "fixture-primary"
SECONDARY = "fixture-secondary"


def make_result(query: PriceQuery, *, unavailable: bool = False) -> SmartResult:
    def station(name, price, **extra):
        values = {
            "id": name, "name": f"Simulated {name}", "location": ORIGIN, "price_per_gallon": price,
            "fuel_type": "premium", "payment_type": "credit", "source": PRIMARY,
            "price_updated_at": NOW - timedelta(minutes=9), "fetched_at": NOW,
        }
        return Station.model_validate(values | extra)

    return SmartResult(
        snapshot=SmartSnapshot(
            query=Search(
                origin=ORIGIN, postal_code=query.postal_code, radius_meters=query.radius_miles * 1609.344,
                fuel_type=query.fuel_type, payment_type=query.payment,
            ),
            stations=[
                station("A", "4.379"), station("B", "4.239"),
                station("Cash only", "3.999", payment_type="cash"),
                station("Unknown payment", "3.899", payment_type="unknown"),
                station("Unknown report date", "3.799", price_updated_at=None),
                station("Old quote", "3.699", price_updated_at=NOW - timedelta(days=2)),
                station("Member only", "3.599", membership_required="club"),
                station("Outside radius", "3.499", location=Point(lat=34.13, lng=-118.24)),
                station("Unapproved source", "3.399", source="fictional-unapproved"),
            ],
            source_statuses=[
                SourceStatus(source=PRIMARY, status="unavailable" if unavailable else "ok"),
                SourceStatus(source=SECONDARY, status="unavailable"),
                SourceStatus(source="fictional-unapproved", status="ok"),
            ],
            collected_at=NOW, expires_at=NOW + timedelta(minutes=10),
        ),
        signature="fixture-only", upstream_calls={},
    )


async def lookup(query: PriceQuery) -> PriceAnswer:
    if query.postal_code != "90012":
        return PriceAnswer(data_mode="synthetic_fixture", coverage="unsupported_location", result="not_checked")
    return project_exact_prices(
        make_result(query), query, now=NOW, allowed_sources=frozenset({PRIMARY, SECONDARY}),
        data_mode="synthetic_fixture",
    )


if __name__ == "__main__":
    from gaswise.integrations.mcp_prices import build_price_server

    build_price_server(lookup).run(transport="stdio")
