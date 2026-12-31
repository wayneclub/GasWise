from datetime import UTC, datetime
from decimal import Decimal

import pytest

from gaswise.domain.pricing.trend_analysis import (
    analyze_price_band,
    analyze_series_history,
    analyze_station_history,
    analyze_weekend_cycle,
    calculate_percentile,
)


def test_percentile_calculation():
    prices = [Decimal("5.00"), Decimal("5.10"), Decimal("5.20"), Decimal("5.30")]
    # target is below all
    assert calculate_percentile(prices, Decimal("4.90")) == 0.0
    # target is above all
    assert calculate_percentile(prices, Decimal("5.50")) == 100.0
    # target is min element (less=0, equal=1 -> 0.5/4 = 12.5%)
    assert calculate_percentile(prices, Decimal("5.00")) == 12.5


def test_price_band_near_low_suggests_filling_tank():
    # 30-day prices where latest is near low
    prices = [Decimal("5.50"), Decimal("5.40"), Decimal("5.30"), Decimal("5.20"), Decimal("5.05")]
    analysis = analyze_price_band(prices, current_price=Decimal("5.05"))
    assert analysis["band"] == "near_low"
    assert analysis["is_cycle_low"] is True
    assert analysis["is_cycle_high"] is False
    assert analysis["min_price"] == "5.05"
    assert analysis["max_price"] == "5.50"
    assert "建議把握時機加滿" in analysis["advice"]


def test_price_band_near_high_suggests_partial_fill():
    # 30-day prices where latest is near high
    prices = [Decimal("5.00"), Decimal("5.05"), Decimal("5.10"), Decimal("5.15"), Decimal("5.85")]
    analysis = analyze_price_band(prices, current_price=Decimal("5.85"))
    assert analysis["band"] == "near_high"
    assert analysis["is_cycle_low"] is False
    assert analysis["is_cycle_high"] is True
    assert "先加半箱應急" in analysis["advice"]


def test_price_band_mid_range():
    prices = [Decimal("5.00"), Decimal("5.20"), Decimal("5.40"), Decimal("5.60")]
    analysis = analyze_price_band(prices, current_price=Decimal("5.30"))
    assert analysis["band"] == "mid_range"
    assert analysis["is_cycle_low"] is False
    assert analysis["is_cycle_high"] is False
    assert "常態價格區間" in analysis["advice"]


def test_weekend_cycle_on_thursday_with_rising_trend():
    # Thursday: 2026-10-29
    thursday = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)
    observations = [
        {"price": "5.00", "reported_at": "2026-10-22T10:00:00Z"},
        {"price": "5.05", "reported_at": "2026-10-24T10:00:00Z"},
        {"price": "5.25", "reported_at": "2026-10-28T10:00:00Z"},
        {"price": "5.30", "reported_at": "2026-10-29T10:00:00Z"},
    ]
    cycle = analyze_weekend_cycle(observations, now=thursday)
    assert cycle["day_of_week"] == "Thursday"
    assert cycle["is_pre_weekend"] is True
    assert cycle["pre_weekend_hike_risk"] is True
    assert cycle["risk_level"] == "high"
    assert cycle["trend"] == "rising"
    assert "強烈建議今日加滿" in cycle["message"]


def test_weekend_cycle_on_monday_is_low_risk():
    # Monday: 2026-10-26
    monday = datetime(2026, 10, 26, 12, 0, tzinfo=UTC)
    observations = [
        {"price": "5.20", "reported_at": "2026-10-24T10:00:00Z"},
        {"price": "5.18", "reported_at": "2026-10-26T10:00:00Z"},
    ]
    cycle = analyze_weekend_cycle(observations, now=monday)
    assert cycle["day_of_week"] == "Monday"
    assert cycle["is_pre_weekend"] is False
    assert cycle["pre_weekend_hike_risk"] is False
    assert cycle["risk_level"] == "low"
    assert "週初油價回檔平穩期" in cycle["message"]


def test_station_history_analysis_integration():
    observations = [
        {"price": "5.10", "reported_at": "2026-10-15T10:00:00Z"},
        {"price": "5.15", "reported_at": "2026-10-20T10:00:00Z"},
        {"price": "5.20", "reported_at": "2026-10-28T10:00:00Z"},
    ]
    now = datetime(2026, 10, 29, 10, 0, tzinfo=UTC)
    result = analyze_station_history(observations, now=now)
    assert result["observation_count"] == 3
    assert result["price_band"]["min_price"] == "5.10"
    assert result["price_band"]["max_price"] == "5.20"
    assert result["weekend_cycle"]["is_pre_weekend"] is True


@pytest.mark.parametrize("day, name", [(29, "Thursday"), (30, "Friday")])
@pytest.mark.parametrize(
    "latest, trend, hike_risk, risk_level",
    [("5.30", "rising", True, "high"), ("5.00", "stable", True, "medium"), ("4.70", "falling", False, "low")],
)
def test_pre_weekend_codes_the_frontend_builds_its_text_from(day, name, latest, trend, hike_risk, risk_level):
    observations = [
        {"price": "5.00", "reported_at": "2026-10-22T10:00:00Z"},
        {"price": "5.00", "reported_at": "2026-10-24T10:00:00Z"},
        {"price": latest, "reported_at": "2026-10-27T10:00:00Z"},
        {"price": latest, "reported_at": "2026-10-28T10:00:00Z"},
    ]
    cycle = analyze_weekend_cycle(observations, now=datetime(2026, 10, day, 12, 0, tzinfo=UTC))
    assert (cycle["day_of_week"], cycle["trend"]) == (name, trend)
    assert (cycle["pre_weekend_hike_risk"], cycle["risk_level"]) == (hike_risk, risk_level)


def test_price_band_without_prices_has_no_percentile():
    analysis = analyze_price_band([])
    assert analysis["band"] == "mid_range"
    assert analysis["percentile"] is None


def _report(price, day, **fields):
    return {"price": price, "reported_at": f"2026-10-{day}T10:00:00Z", "observed_at": f"2026-10-{day}T11:00:00Z", **fields}


@pytest.mark.parametrize(
    "prices, latest, band",
    [
        (("5.50", "5.30", "5.10", "4.90"), "4.90", "near_low"),
        (("4.90", "5.10", "5.30", "5.50"), "5.50", "near_high"),
        (("4.90", "5.50", "5.10", "5.30", "5.20"), "5.20", "mid_range"),
    ],
)
@pytest.mark.parametrize("newest_first", [True, False])
def test_station_band_compares_the_latest_price(prices, latest, band, newest_first):
    observations = [_report(price, 20 + i) for i, price in enumerate(prices)]
    if newest_first:  # the order the history store returns
        observations.reverse()
    result = analyze_station_history(observations)["price_band"]
    assert (result["current_price"], result["band"]) == (latest, band)


def test_station_band_stays_within_the_latest_price_series():
    cash = [_report(p, d, payment_type="cash") for p, d in (("4.50", 25), ("4.55", 23), ("4.60", 21))]
    credit = [_report(p, d, payment_type="credit") for p, d in (("5.10", 26), ("5.30", 24), ("5.50", 22))]
    result = analyze_station_history([*credit, *cash])
    assert result["price_band"]["band"] == "near_low"
    assert (result["price_band"]["min_price"], result["price_band"]["max_price"]) == ("5.10", "5.50")
    assert result["observation_count"] == 6


def test_station_band_dates_daily_checks_by_collection_time():
    # The older report was checked again later, so it is the latest price.
    checked = {**_report("4.90", 20), "observed_at": "2026-10-28T11:00:00Z", "observation_kind": "daily_check"}
    result = analyze_station_history([_report("5.50", 27), _report("5.30", 25), checked])["price_band"]
    assert (result["current_price"], result["band"]) == ("4.90", "near_low")


def test_each_payment_condition_is_compared_only_with_itself():
    observations = [
        _report("5.20", 20, payment_type="credit", condition="normal"),
        _report("4.80", 19, payment_type="cash", condition="normal"),
        _report("5.00", 18, payment_type="credit", condition="normal"),
        _report("5.00", 17, payment_type="cash", condition="normal"),
        _report("4.50", 16, payment_type="cash", condition="member"),
    ]
    assert [
        (s["payment_type"], s["condition"], s["price_band"]["current_price"], s["price_band"]["band"], s["observation_count"])
        for s in analyze_series_history(observations)
    ] == [
        ("credit", "normal", "5.20", "near_high", 2),
        ("cash", "normal", "4.80", "near_low", 2),
        ("cash", "member", "4.50", "mid_range", 1),
    ]


def test_weekend_trend_ignores_other_payment_series():
    # Credit is flat; the older, cheaper cash reports must not make it look like a rise.
    credit = [_report("5.40", d, payment_type="credit") for d in (28, 27, 26)]
    cash = [_report("4.90", d, payment_type="cash") for d in (24, 23, 22)]
    cycle = analyze_station_history([*credit, *cash], now=datetime(2026, 10, 29, 19, 0, tzinfo=UTC))["weekend_cycle"]
    assert (cycle["trend"], cycle["risk_level"]) == ("stable", "medium")


def test_weekend_trend_dates_daily_checks_by_collection_time():
    checked = [
        {**_report("4.90", 20), "observed_at": f"2026-10-{day}T11:00:00Z", "observation_kind": "daily_check"}
        for day in (27, 28)
    ]
    cycle = analyze_weekend_cycle([_report("5.30", 24), _report("5.30", 25), *checked])
    assert cycle["trend"] == "falling"


def test_weekday_follows_los_angeles_instead_of_utc():
    # 02:00 UTC on Thursday is still Wednesday evening in Los Angeles.
    cycle = analyze_weekend_cycle([], now=datetime(2026, 10, 29, 2, 0, tzinfo=UTC))
    assert (cycle["day_of_week"], cycle["is_pre_weekend"]) == ("Wednesday", False)
