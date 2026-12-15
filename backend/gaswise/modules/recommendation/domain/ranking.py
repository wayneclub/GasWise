"""Pure ranking: score routed candidates, compare them with the nearest station, and order
them per strategy. No I/O; every function is deterministic for the same inputs."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from gaswise.contracts.search import (
    BreakEven,
    Decision,
    PriceComparison,
    RankedStation,
    StrategyRecommendation,
    TopTierPreference,
)
from gaswise.domain.pricing.comparison import (
    cashback_rate,
    comparable_prices,
    comparison_price,
    matches_brand,
    net_purchase_price,
)
from gaswise.modules.recommendation.domain.fuel import METERS_PER_MILE, route_fuel
from gaswise.shared.geo import distance_meters

STRATEGIES = ("cheapest_overall", "fastest_stop", "best_value", "on_my_route")
LEADERBOARD_SIZE = 3


def money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Cost:
    """Full-precision costs for ordering and break-even decisions; rows carry rounded money."""

    detour: Decimal
    time: Decimal
    actual: Decimal
    upper: Decimal
    minutes: Decimal
    lower_fuel: Decimal
    upper_fuel: Decimal

    def bounds(self, strategy):
        """Observed comparable cost range on the strategy's cost basis."""
        delta = self.time if strategy == "best_value" else Decimal(0)
        return money(self.lower_fuel + delta), money(self.upper_fuel + delta)


def freshness(age):
    if age is None:
        return "unknown"
    return "fresh" if age <= 60 else "aging" if age <= 360 else "stale"


def shortlist(selections, query, limit):
    """Nearest candidates to route; explicitly compared stations always stay in."""
    if len(selections) <= limit:
        return selections
    ordered = sorted(selections, key=lambda s: (distance_meters(query.origin, s.station.location), s.key))
    explicit = [s for s in ordered if s.key in query.comparison_station_ids]
    nearby = [s for s in ordered if s.key not in query.comparison_station_ids]
    return [*nearby[: max(0, limit - len(explicit))], *explicit]


def score(selection, route, baseline, baseline_fuel, consumption, query, now):
    """One routed candidate as a ranked row plus its full-precision cost."""
    station = selection.station
    age = (now - station.price_updated_at).total_seconds() / 60 if station.price_updated_at else None
    miles = Decimal(str(max(0, route.distance_meters - baseline.distance_meters))) / METERS_PER_MILE
    minutes = Decimal(str(max(0, route.duration_seconds - baseline.duration_seconds))) / 60
    price = comparison_price(station)
    cashback = cashback_rate(station, query)
    purchase = price * query.gallons
    reward = purchase * cashback
    net_purchase = purchase - reward
    trip_fuel = route_fuel(route, consumption)
    extra_fuel = max(Decimal(0), trip_fuel - baseline_fuel)
    detour = extra_fuel * price
    time = (minutes + query.stop_minutes) / 60 * query.time_value_per_hour
    low, high, spread, agreement, quality, count = comparable_prices(selection, now)
    multiplier = query.gallons * (1 - cashback) + extra_fuel
    cost = Cost(
        detour=detour,
        time=time,
        actual=net_purchase + detour,
        upper=high * multiplier + time,
        minutes=minutes,
        lower_fuel=low * multiplier,
        upper_fuel=high * multiplier,
    )
    low_cost, high_cost = cost.bounds(query.strategy)
    row = RankedStation(
        station=station,
        route=route,
        detour_miles=miles.quantize(Decimal("0.001")),
        extra_travel_minutes=minutes.quantize(Decimal("0.01")),
        stop_minutes=query.stop_minutes,
        purchase_cost=money(purchase),
        credit_cashback_amount=money(reward),
        net_purchase_cost=money(net_purchase),
        detour_fuel_cost=money(detour),
        detour_fuel_gallons=extra_fuel,
        mpg_used=consumption.mpg_used,
        fuel_consumption_basis=consumption.basis,
        route_fuel_gallons=trip_fuel,
        baseline_fuel_gallons=baseline_fuel,
        fuel_model=consumption,
        actual_fuel_cost=money(net_purchase + detour),
        time_cost=money(time),
        generalized_trip_cost=money(net_purchase + detour + time),
        price_age_minutes=max(0, age) if age is not None else None,
        freshness=freshness(age),
        price_comparison=PriceComparison(
            station_key=selection.key,
            selected_source=station.source,
            selection_reason=selection.reason,
            evidence=selection.evidence,
            eligible_source_count=count,
            price_spread=spread,
            agreement=agreement,
            quality=quality,
            comparable_cost_min=low_cost,
            comparable_cost_max=high_cost,
        ),
    )
    return row, cost


class Ranking:
    """Orders scored rows. `costs` maps each row's station key to its Cost."""

    def __init__(self, rows, costs, query):
        self.rows, self.costs, self.query = rows, costs, query

    def cost(self, row) -> Cost:
        return self.costs[row.price_comparison.station_key]

    def key(self, strategy):
        brands = self.query.preferred_brands

        def order(row):
            cost = self.cost(row)
            primary = {"fastest_stop": cost.minutes, "best_value": cost.upper}.get(strategy, cost.actual)
            secondary = cost.actual if strategy == "fastest_stop" else cost.minutes
            return primary, secondary, not matches_brand(row.station, brands), row.price_comparison.station_key

        return order

    def attach_break_even(self):
        """Compare every row with the quickest stop, the user's default alternative."""
        if not self.rows:
            return
        query = self.query
        nearest = min(self.rows, key=lambda r: (self.cost(r).minutes, self.cost(r).actual, r.price_comparison.station_key))
        reference = self.cost(nearest)
        for row in self.rows:
            savings = net_purchase_price(nearest.station, query) - net_purchase_price(row.station, query)
            cost = self.cost(row)
            overhead = cost.detour - reference.detour
            time_overhead = cost.time - reference.time
            fuel_savings = savings * query.gallons - overhead
            generalized_savings = fuel_savings - time_overhead
            row.break_even = BreakEven(
                reference_station_key=nearest.price_comparison.station_key,
                reference_station_id=nearest.station.id,
                reference_station_name=nearest.station.name,
                price_savings_per_gallon=savings,
                additional_fuel_cost=money(overhead),
                additional_time_cost=money(time_overhead),
                fuel_only_gallons=max(Decimal(0), overhead) / savings if savings > 0 else None,
                including_time_gallons=max(Decimal(0), overhead + time_overhead) / savings if savings > 0 else None,
                fuel_savings_at_requested_gallons=money(fuel_savings),
                generalized_savings_at_requested_gallons=money(generalized_savings),
                worthwhile_fuel_only=fuel_savings > 0,
                worthwhile_including_time=generalized_savings > 0,
            )
            if savings > 0:
                if query.strategy == "best_value":
                    overhead += time_overhead
                row.break_even_gallons_vs_nearest = money(max(Decimal(0), overhead) / savings)

    def ordered(self, strategy):
        """Rows in strategy order, with the TOP TIER note when that preference reordered them."""
        rows = sorted(self.rows, key=self.key(strategy))
        if strategy == "best_value":
            return self.prefer_top_tier(rows)
        return rows, None

    def prefer_top_tier(self, ordered):
        """Cost stays primary: a TOP TIER station only leads when within the margin of the best."""
        query = self.query
        if not query.prefer_top_tier or not ordered or ordered[0].station.top_tier_brand:
            return ordered, None
        margin = query.top_tier_margin_per_gallon * query.gallons
        best = self.cost(ordered[0]).upper
        for index, row in enumerate(ordered[1:], start=1):
            extra = self.cost(row).upper - best
            if extra > margin:
                break
            if row.station.top_tier_brand:
                note = TopTierPreference(station_name=ordered[0].station.name, extra_cost=money(extra), margin=money(margin))
                return [row, *ordered[:index], *ordered[index + 1 :]], note
        return ordered, None

    def recommendations(self, statuses):
        """Per-strategy winner, decision and top rows. Only leaderboard rows are copied."""
        recommendations, leaderboards = {}, {}
        for strategy in STRATEGIES:
            available = self.query.trip_mode == "on_route" or strategy != "on_my_route"
            ordered, preference = self.ordered(strategy) if available else ([], None)

            def bounds(row, strategy=strategy):
                return self.cost(row).bounds(strategy)

            board = []
            for row in ordered[:LEADERBOARD_SIZE]:
                low, high = bounds(row)
                comparison = row.price_comparison.model_copy(update={"comparable_cost_min": low, "comparable_cost_max": high})
                board.append(row.model_copy(update={"price_comparison": comparison}))
            leaderboards[strategy] = board
            winner = board[0] if board else None
            recommendations[strategy] = StrategyRecommendation(
                station_key=winner.price_comparison.station_key if winner else None,
                station=winner.station if winner else None,
                actual_fuel_cost=winner.actual_fuel_cost if winner else None,
                generalized_trip_cost=winner.generalized_trip_cost if winner else None,
                extra_travel_minutes=winner.extra_travel_minutes if winner else None,
                top_tier_preferred_over=preference,
                decision=decide(ordered, statuses, strategy, bounds) if available else None,
                unavailable_reason="requires_on_route_trip"
                if not available
                else "no_eligible_stations"
                if not winner
                else None,
            )
        return recommendations, leaderboards


def displayed(results, query, result_limit):
    """The visible page; explicitly added stations stay visible outside the shortlist."""
    compared = [row for row in results if row.price_comparison.station_key in query.comparison_station_ids]
    limit = min(250, result_limit) if result_limit is not None else query.max_results
    page = results[:limit]
    if any(row not in page for row in compared):
        page = [*page[: max(0, limit - len(compared))], *compared]
    return page


def comparison_bounds(row):
    return row.price_comparison.comparable_cost_min, row.price_comparison.comparable_cost_max


def decide(results, statuses, strategy, bounds=comparison_bounds):
    if not results:
        return Decision(
            recommended_station_id=None,
            status="no_eligible_stations",
            reason="No eligible station with a usable route.",
        )
    winner = results[0]
    others = results[1:]
    if strategy == "fastest_stop":
        return Decision(
            recommended_station_id=winner.station.id,
            status="uncertain",
            reason="Fastest estimated route among candidates; queues and stop durations are not measured.",
        )
    if any(r.route.source == "straight_line_estimate" for r in results):
        state, reason = (
            "uncertain",
            "Some candidate driving costs use geometric estimates; road barriers and traffic may change the recommendation.",
        )
    elif all(r.price_comparison.eligible_source_count == 1 for r in results):
        state, reason = (
            "single_source",
            "Comparable purchase conditions have only one source per station; price accuracy is not corroborated.",
        )
    elif (
        others
        and all(r.price_comparison.quality == "corroborated" and r.freshness == "fresh" for r in results)
        and all(s.status == "ok" for s in statuses)
        and bounds(winner)[1] < min(bounds(r)[0] for r in others)
    ):
        state, reason = (
            "robust",
            "Winner stays cheaper throughout the observed comparable quote ranges, among these candidates. This is not an accuracy guarantee.",
        )
    else:
        state, reason = (
            "uncertain",
            "Observed cost ranges overlap, sources conflict, or freshness/purchase conditions/coverage are incomplete; confirm price before a detour.",
        )
    nominal = winner.generalized_trip_cost if strategy == "best_value" else winner.actual_fuel_cost
    runner = (
        (others[0].generalized_trip_cost if strategy == "best_value" else others[0].actual_fuel_cost)
        if others
        else None
    )
    return Decision(
        recommended_station_id=winner.station.id,
        status=state,
        reason=reason,
        savings_vs_runner_up=money(runner - nominal) if runner is not None else None,
    )
