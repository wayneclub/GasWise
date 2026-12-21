"""Pins pure pricing output (comparison, payment, ranking) for a fixed candidate set and clock."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from gaswise.contracts.common import Point, Route, SourceStatus, Station
from gaswise.contracts.search import Search
from gaswise.domain.pricing.comparison import comparable_prices, select_prices
from gaswise.domain.pricing.payment import infer_payment, snapshot_history
from gaswise.modules.recommendation.domain.fuel import fuel_model, route_fuel
from gaswise.modules.recommendation.domain.ranking import Ranking, decide, displayed, score
from tests.golden.support import assert_golden

NOW = datetime(2026, 6, 1, 18, 0, tzinfo=UTC)
ORIGIN = Point(lat=34.0, lng=-118.0)
DESTINATION = Point(lat=34.2, lng=-118.0)


def quote(station_id, name, lat, price, *, source="google_places", age=10, payment="credit", canonical=None, **kw):
    return Station(
        id=station_id,
        canonical_id=canonical,
        name=name,
        location=Point(lat=lat, lng=-118.0),
        fuel_type=kw.pop("fuel_type", "premium"),
        octane=kw.pop("octane", 91),
        price_per_gallon=Decimal(price),
        fetched_at=NOW,
        price_updated_at=NOW - timedelta(minutes=age),
        source=source,
        payment_type=payment,
        **kw,
    )


def candidates():
    return [
        # Arco: two corroborating sources for one canonical station.
        quote("gp-arco", "Arco", 34.002, "5.89", canonical="google_places:arco"),
        quote("gb-arco", "Arco", 34.002, "5.87", source="gasbuddy_web", canonical="google_places:arco", age=30),
        # Chevron: TOP TIER, conflicting older quote.
        quote("gp-chev", "Chevron", 34.001, "6.09", canonical="google_places:chev", top_tier_brand="Chevron"),
        quote("gb-chev", "Chevron", 34.001, "5.49", source="gasbuddy_web", canonical="google_places:chev", age=400),
        # Shell: 93 octane, preferred brand candidate.
        quote("gp-shell", "Shell", 34.004, "6.29", canonical="google_places:shell", octane=93,
              top_tier_brand="Shell"),
        # Cash-only quote and its credit twin.
        quote("gb-76-cash", "76", 34.006, "5.59", source="gasbuddy_web", payment="cash", canonical="google_places:76"),
        quote("gb-76-credit", "76", 34.006, "5.69", source="gasbuddy_web", canonical="google_places:76"),
        # Membership warehouse with unknown payment.
        quote("gp-costco", "Costco Gasoline", 34.010, "5.19", payment="unknown", canonical="google_places:costco",
              membership_required="costco"),
        # Unknown-payment Maps quote with a cash peer at the same price.
        quote("gp-valero", "Valero", 34.008, "5.79", payment="unknown", canonical="google_places:valero", octane=None),
        quote("gb-valero", "Valero", 34.008, "5.79", source="gasbuddy_web", payment="cash",
              canonical="google_places:valero", octane=None),
        # Closed station and a stale quote.
        quote("gp-closed", "Mobil", 34.003, "4.99", canonical="google_places:mobil", open_now=False),
        quote("gp-stale", "Gulf", 34.012, "4.89", canonical="google_places:gulf", age=3000),
    ]


def route_for(origin, destination, via):
    """Deterministic geometric routes: detour grows with distance north of origin."""
    offset = abs(via.lat - origin.lat) if via is not None else 0
    base = 0.0
    if destination != origin:
        base = 0.2 * 111_000
    distance = base + offset * 2 * 111_000 + (300 if via is not None else 0)
    return Route(distance_meters=distance, duration_seconds=distance / 13 + (60 if via else 0), source="fixture")


def rank(**options):
    query = Search(origin=ORIGIN, **options)
    on_route = query.trip_mode == "on_route"
    destination = query.destination if on_route else query.origin
    baseline = route_for(query.origin, destination, None) if on_route else Route(
        distance_meters=0, duration_seconds=0, source="no_trip"
    )
    selections, excluded, warnings = select_prices(candidates(), query, NOW)
    consumption = fuel_model(query)
    baseline_fuel = route_fuel(baseline, consumption)
    rows, costs = [], {}
    for selection in selections:
        row, cost = score(
            selection, route_for(query.origin, destination, selection.station.location),
            baseline, baseline_fuel, consumption, query, NOW,
        )
        rows.append(row)
        costs[row.price_comparison.station_key] = cost
    statuses = [SourceStatus(source="fixture", status="ok")]
    ranking = Ranking(rows, costs, query)
    ranking.attach_break_even()
    recommendations, leaderboards = ranking.recommendations(statuses)
    results, preference = ranking.ordered(query.strategy)
    return {
        "excluded": excluded,
        "warnings": warnings,
        "order": [row.price_comparison.station_key for row in results],
        "page": displayed(results, query, None),
        "top_tier_preference": preference,
        "decision": decide(results, statuses, query.strategy),
        "recommendations": recommendations,
        "leaderboards": {k: [r.price_comparison.station_key for r in v] for k, v in leaderboards.items()},
        "costs": {key: vars(cost) for key, cost in sorted(costs.items())},
    }


RANK_CASES = {
    "default_cheapest": {},
    "fastest_stop": {"strategy": "fastest_stop"},
    "best_value_time": {"strategy": "best_value", "time_value_per_hour": "30", "gallons": "14"},
    "best_value_no_top_tier_pref": {"strategy": "best_value", "time_value_per_hour": "30", "prefer_top_tier": False},
    "best_value_top_tier_margin": {"strategy": "best_value", "top_tier_margin_per_gallon": "0.50"},
    "cash_payment": {"payment_type": "cash"},
    "cash_or_credit_cashback": {"payment_type": "cash_or_credit", "credit_cashback_percent": "3"},
    "unknown_payment_markup": {"allow_unknown_payment": True, "unknown_payment_credit_markup": "0.10"},
    "costco_membership": {"memberships": ["costco"], "allow_unknown_payment": True},
    "octane_93": {"required_octane": 93},
    "octane_verified_only": {"required_octane": 91, "octane_policy": "verified_only"},
    "on_my_route": {"strategy": "on_my_route", "trip_mode": "on_route", "destination": DESTINATION,
                    "time_value_per_hour": "20", "mpg": "25"},
    "brands_and_ignore_hours": {"preferred_brands": ["Shell"], "excluded_brands": ["76"], "opening_policy": "ignore",
                                "max_price_age_minutes": 10080},
}


@pytest.mark.parametrize("case", sorted(RANK_CASES))
def test_ranking_golden(case):
    assert_golden(f"ranking_{case}", rank(**RANK_CASES[case]))


def test_comparison_golden():
    out = {}
    for case, options in {"credit": {}, "cash_or_credit": {"payment_type": "cash_or_credit"},
                          "unknown_allowed": {"allow_unknown_payment": True}}.items():
        selected, excluded, warnings = select_prices(candidates(), Search(origin=ORIGIN, **options), NOW)
        out[case] = {
            "excluded": excluded,
            "warnings": warnings,
            "selections": [
                {"key": s.key, "reason": s.reason, "station": s.station, "evidence": s.evidence,
                 "comparable": comparable_prices(s, NOW)}
                for s in selected
            ],
        }
    assert_golden("comparison_select_prices", out)


def test_payment_golden():
    records = candidates()
    unknown = [r for r in records if r.payment_type == "unknown"]
    history = []
    for day in range(4):
        at = NOW - timedelta(days=day + 1)
        for payment, price in (("cash", "5.59"), ("credit", "5.69")):
            history.append(quote("gp-valero", "Valero", 34.008, price, payment=payment, canonical="google_places:valero",
                                 octane=None).model_copy(update={"price_updated_at": at}))
    out = {
        "infer": {s.id: infer_payment(s, records, history, NOW) for s in unknown},
        "snapshot_history": snapshot_history(unknown[1], [h.model_dump(mode="json") for h in history]),
    }
    assert_golden("payment_inference", out)
