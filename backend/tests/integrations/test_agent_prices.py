from datetime import timedelta

import pytest

from gaswise.domain.pricing.comparison import select_prices
from gaswise.integrations.agent_prices import PriceQuery, project_exact_prices
from tests.fixtures.agent_price_server import NOW, PRIMARY, SECONDARY, lookup, make_result


def query(**changes):
    return PriceQuery.model_validate(
        {"postal_code": "90012", "fuel_type": "premium", "payment": "credit"} | changes
    )


async def test_only_exact_current_card_quotes_in_pump_price_order():
    answer = await lookup(query())
    assert answer.data_mode == "synthetic_fixture"
    assert answer.coverage == "partial"
    assert answer.result == "matches"
    assert [q.price_per_gallon for q in answer.quotes] == ["4.239", "4.379"]
    first = answer.quotes[0]
    assert first.source == PRIMARY
    assert first.reported_at == NOW - timedelta(minutes=9)
    assert first.retrieved_at == NOW
    assert first.payment == "credit"
    assert first.fuel_type == "premium"
    assert "signature" not in answer.model_dump_json()


async def test_exact_cash_and_limit():
    assert [q.price_per_gallon for q in (await lookup(query(payment="cash"))).quotes] == ["3.999"]
    assert [q.price_per_gallon for q in (await lookup(query(limit=1))).quotes] == ["4.239"]


async def test_no_matches_are_distinct_from_unsupported_location():
    empty = await lookup(query(fuel_type="diesel"))
    assert (empty.coverage, empty.result, empty.quotes) == ("partial", "no_exact_matches", [])
    unsupported = await lookup(query(postal_code="10001"))
    assert (unsupported.coverage, unsupported.result) == ("unsupported_location", "not_checked")


def test_unavailable_does_not_reuse_unauthorized_or_failed_provider_quotes():
    q = query()
    answer = project_exact_prices(
        make_result(q, unavailable=True), q, now=NOW, allowed_sources=frozenset({PRIMARY, SECONDARY}),
        data_mode="synthetic_fixture",
    )
    assert (answer.coverage, answer.result, answer.quotes) == ("unavailable", "not_checked", [])


def test_snapshot_cannot_be_used_for_a_different_search():
    q = query()
    with pytest.raises(ValueError, match="does not match"):
        project_exact_prices(
            make_result(q), query(radius_miles=4), now=NOW, allowed_sources=frozenset({PRIMARY}),
            data_mode="synthetic_fixture",
        )



def test_same_verified_rows_as_existing_selector():
    q = query()
    result = make_result(q)
    baseline, _, _ = select_prices(result.snapshot.stations[:2], result.snapshot.query, NOW)
    answer = project_exact_prices(
        result, q, now=NOW, allowed_sources=frozenset({PRIMARY}), data_mode="synthetic_fixture",
    )
    expected = sorted((r.station.price_per_gallon, r.key, r.station.price_updated_at) for r in baseline)
    assert [(row.price_per_gallon, row.station_id, row.reported_at) for row in answer.quotes] == [
        (format(value, "f"), key, reported_at) for value, key, reported_at in expected
    ]


def test_expired_snapshot_is_not_served_as_a_current_lookup():
    q = query()
    result = make_result(q)
    answer = project_exact_prices(
        result, q, now=result.snapshot.expires_at, allowed_sources=frozenset({PRIMARY}),
        data_mode="synthetic_fixture",
    )
    assert (answer.coverage, answer.result, answer.quotes) == ("unavailable", "not_checked", [])
