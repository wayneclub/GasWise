"""Auditable multi-source rules, not a learned estimate of source accuracy."""

import math
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from statistics import median

from pydantic import ValidationError

from gaswise.contracts.common import Station
from gaswise.contracts.search import PriceEvidence, Search
from gaswise.domain.pricing.grades import octane_floor, station_octane_inference
from gaswise.domain.pricing.payment import infer_payment, source_family


@dataclass
class Selection:
    station: Station
    key: str
    quotes: list[Station]
    evidence: list[PriceEvidence]
    reason: str


def distance_meters(a, b):
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    h = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b.lng - a.lng) / 2) ** 2
    )
    return 6371000 * 2 * math.asin(math.sqrt(min(1, h)))


def search_limit_meters(query) -> float:
    """Soft boundary: a station just past the chosen radius stays eligible and detour cost ranks it."""
    return min(50000, query.radius_meters + max(800, query.radius_meters * 0.2))


def ineligible(station: Station, query: Search, now: datetime) -> str | None:
    if station.price_per_gallon < Decimal("1.00") or station.price_per_gallon > Decimal("15.00"):
        return "price_outlier_suspected"
    if station.fuel_type != query.fuel_type:
        return "wrong_fuel_type"
    station_key = station.canonical_id or f"{station.source}:{station.id}"
    if (query.require_origin_radius and station_key not in query.comparison_station_ids
            and distance_meters(query.origin, station.location) > search_limit_meters(query)):
        return "outside_search_radius"
    if station.membership_required and station.membership_required not in query.memberships:
        return "membership_required"
    if query.required_octane is not None:
        floor = octane_floor(station, query)
        if floor is None or floor < query.required_octane:
            return "octane_not_verified_or_mismatch"
    if station.payment_type == "unknown" and not query.allow_unknown_payment:
        return "payment_type_unverified"
    if query.payment_type != "cash_or_credit" and station.payment_type != "unknown" and station.payment_type != query.payment_type:
        return "payment_type_mismatch"
    age = (now - station.price_updated_at).total_seconds() / 60 if station.price_updated_at else None
    if age is not None and age < -5:
        return "future_price_timestamp"
    if age is not None and age >= min(query.max_price_age_minutes, 4320):
        return "stale_price"
    if age is None and (now - station.fetched_at).total_seconds() >= 21600:
        return "stale_price"
    return None


CLOSED_BUSINESS = {"temporarily_closed", "permanently_closed"}


def merged_opening(*records) -> dict:
    """Combine one station's opening evidence: any closed report wins over open or unknown."""
    open_values = [r.open_now for r in records if r is not None]
    statuses = [r.business_status for r in records if r is not None and r.business_status]
    return {
        "open_now": False if False in open_values else True if True in open_values else None,
        "business_status": next((s for s in statuses if s in CLOSED_BUSINESS), None)
        or next(iter(statuses), None),
    }


def closed_reason(records: list[Station], query: Search) -> str | None:
    """Opening status belongs to the station, so any source reporting it closed excludes all quotes."""
    if query.opening_policy == "ignore":
        return None
    if any(r.business_status in CLOSED_BUSINESS or r.open_now is False for r in records):
        return "station_closed"
    if query.opening_policy == "require_open" and not any(r.open_now for r in records):
        return "opening_status_unknown"
    return None


def top_tier_reason(records: list[Station], query: Search) -> str | None:
    if query.top_tier_only and not any(r.top_tier_brand for r in records):
        return "not_top_tier"
    return None


def comparison_price(station: Station) -> Decimal:
    return station.comparison_price_per_gallon or station.price_per_gallon


def cashback_rate(station: Station, query: Search) -> Decimal:
    # Keep raw payment provenance intact. Unknown quotes use the user's selected
    # card assumption only when explicitly allowed; cash never earns card rewards.
    uses_credit = station.payment_type == "credit" or (
        station.payment_type == "unknown" and query.payment_type != "cash"
    )
    return query.credit_cashback_percent / 100 if uses_credit else Decimal(0)


def net_purchase_price(station: Station, query: Search) -> Decimal:
    return comparison_price(station) * (1 - cashback_rate(station, query))


def identity(station):
    """Explicit crosswalk only. Nearby stations or similar brand names are not identity evidence."""
    return station.canonical_id or f"{station.source}:{station.id}"


def prepare_station(station, peers, query, now):
    """Attach payment and octane inference and the payment-adjusted comparison price."""
    inference = station_octane_inference(station, query)
    history = []
    for row in station.payment_history:
        try:
            history.append(Station.model_validate(row))
        except (ValidationError, TypeError, ValueError):
            continue
    payment = infer_payment(station, peers, history, now)
    station = station.model_copy(update={"payment_inference": payment})
    unknown_card = station.payment_type == "unknown" and query.payment_type != "cash"
    adjustment = query.unknown_payment_credit_markup if unknown_card else Decimal(0)
    if unknown_card and payment["classification"] in {"same_price", "credit"}:
        adjustment = Decimal(0)
        if payment.get("spread") is not None and payment["classification"] == "same_price" and payment.get("basis") != "uniform_brand_terms":
            adjustment = Decimal(payment["spread"])
    elif unknown_card and payment["classification"] == "cash" and payment["spread"] is not None:
        adjustment = Decimal(payment["spread"])
        station = station.model_copy(update={"comparison_price_min": station.price_per_gallon, "comparison_price_max": station.price_per_gallon + Decimal(payment["spread_max"])})
        payment["basis"] = "station_history_estimate"
    return station.model_copy(update={"octane_inference": inference, "comparison_price_per_gallon": station.price_per_gallon + adjustment if adjustment else None, "payment_price_adjustment": adjustment})


def group_stations(stations, query, now):
    """Prepared records grouped by station identity, in first-seen order."""
    inference_query = query.model_copy(update={"payment_type": "cash_or_credit", "allow_unknown_payment": True})
    qualified = [s for s in stations if ineligible(s, inference_query, now) is None
                 and closed_reason([s], query) is None and top_tier_reason([s], query) is None]
    # Payment peers must share identity, so index once instead of scanning every station.
    peers_by_identity: dict = {}
    for s in qualified:
        peers_by_identity.setdefault(s.canonical_id or (s.source, s.id), []).append(s)
    groups: dict[str, list[Station]] = {}
    for station in stations:
        peers = peers_by_identity.get(station.canonical_id or (station.source, station.id), [])
        station = prepare_station(station, peers, query, now)
        groups.setdefault(identity(station), []).append(station)
    return groups


def screen_records(key, records, query, now):
    """Evidence for every record, and the records eligible to price this station."""
    eligible, evidence = [], []
    # Anchor on the canonical record itself, never on whichever source arrived first:
    # progressive search merges sources in completion order.
    anchor = min(records, key=lambda r: (f"{r.source}:{r.id}" != key, r.source, r.id, r.payment_type, r.price_per_gallon))
    # A mislocated crosswalk record is not evidence about this station's hours.
    in_place = [r for r in records if distance_meters(anchor.location, r.location) <= 75]
    closed = closed_reason(in_place, query) or top_tier_reason(in_place, query)
    for record in records:
        reason = closed or ineligible(record, query, now)
        if distance_meters(anchor.location, record.location) > 75:
            reason = "station_mapping_location_mismatch"
        evidence.append(
            PriceEvidence(
                source=record.source,
                provider_station_id=record.id,
                price_per_gallon=record.price_per_gallon,
                price_updated_at=record.price_updated_at,
                payment_type=record.payment_type,
                octane=record.octane,
                octane_inference=record.octane_inference,
                eligible=reason is None,
                exclusion_reason=reason,
            )
        )
        if not reason:
            eligible.append(record)
    return eligible, evidence


def pick_quote(eligible, query, now):
    """The quote that prices the station, and the newest usable timestamp (None if unknown)."""
    # Use known timestamps first. A user source preference breaks ties within 30 minutes
    # of the newest quote, never outweighs an arbitrarily newer observation.
    known = [r for r in eligible if r.payment_type != "unknown" and r.price_updated_at is not None and (now-r.price_updated_at).total_seconds() <= 86400]
    # Select purchase conditions before timestamp cohorts: unknown never silently replaces a valid card quote.
    candidates = known or eligible
    dated = [r for r in candidates if r.price_updated_at is not None]
    newest = max((r.price_updated_at for r in dated), default=None)
    cohort = [r for r in dated if (newest - r.price_updated_at).total_seconds() <= 1800] if newest else candidates

    def preference(record):
        priority = (
            query.preferred_sources.index(record.source)
            if record.source in query.preferred_sources
            else len(query.preferred_sources)
        )
        return (
            record.payment_type == "unknown",
            priority,
            -(record.price_updated_at.timestamp() if record.price_updated_at else 0),
            record.source,
            record.id,
        )

    # All-payment searches compare net purchase prices, retaining raw payment provenance.
    if query.payment_type == "cash_or_credit":
        return min(cohort, key=lambda r: (r.payment_type == "unknown", net_purchase_price(r, query), preference(r))), newest
    return min(cohort, key=preference), newest


def changed_quotes(eligible, winner):
    """Newer unknown-payment reports that disagree: change evidence, not a verified card price."""
    if winner.price_updated_at is None:
        return []
    return [r for r in eligible if r.payment_type == "unknown" and r.price_updated_at is not None
            and (r.price_updated_at-winner.price_updated_at).total_seconds() > 1800
            and abs(comparison_price(r)-comparison_price(winner)) > Decimal("0.05")]


def with_place_metadata(winner, records):
    """Fill details and rating from co-located records; the winner's own values take precedence."""
    metadata = {}
    peers = [r for r in records if distance_meters(winner.location, r.location) <= 75]
    for peer in peers:
        for field, value in peer.details.items():
            if value is not None and value != []:
                metadata.setdefault(field, value)
    metadata.update({k: v for k, v in winner.details.items() if v is not None and v != []})
    rated = next((r for r in [winner, *peers] if r.rating is not None), winner)
    return winner.model_copy(update={"details": metadata, "rating": rated.rating, "review_count": rated.review_count, "rating_source": rated.rating_source})


def purchase_conditions(record):
    return record.payment_type, record.octane, record.membership_required


def mark_comparable(evidence, records, winner):
    """Only exactly matching purchase conditions corroborate; unknown ones stay as evidence."""
    target = purchase_conditions(winner)
    for item, record in zip(evidence, records, strict=True):
        item.comparable = item.eligible and purchase_conditions(record) == target
        if not item.comparable:
            item.comparison_exclusion_reason = item.exclusion_reason or "purchase_conditions_not_comparable"


def select_station(key, records, query, now, warnings):
    """One Selection for a station identity, or None when no record is eligible."""
    eligible, evidence = screen_records(key, records, query, now)
    if not eligible:
        return None, len(records)
    excluded = len(records) - len(eligible)
    if query.required_octane is not None and any(r.octane is None for r in eligible):
        warnings.append(
            "Octane eligibility uses a sourced regional estimate; confirm the pump label. "
            "Station " + key + " is not pump-verified."
        )
    winner, newest = pick_quote(eligible, query, now)
    changed = changed_quotes(eligible, winner)
    if changed:
        bounds = [comparison_price(winner), *[comparison_price(r) for r in changed]]
        winner = winner.model_copy(update={"comparison_price_min": min(bounds), "comparison_price_max": max(bounds)})
        warnings.append(f"Possible price change at {key}; newer unknown-payment quotes disagree with the selected payment quote. Recommendation range includes the conflict, not a verified card price.")
    winner = with_place_metadata(winner, records)
    quotes = [r for r in eligible if purchase_conditions(r) == purchase_conditions(winner)]
    mark_comparable(evidence, records, winner)
    reason = (
        "Valid same-day payment-specific quotes first; otherwise latest usable evidence. Timestamp cohort and user preference break ties."
        if newest
        else "Source time unknown; payment specificity then user preference breaks ties."
    )
    if query.payment_type == "cash_or_credit" and query.credit_cashback_percent:
        reason += " Eligible payment quotes compared after user-estimated card rewards."
    if winner.payment_type == "unknown":
        warnings.append(f"Payment basis is unknown for {key}; cash/credit price not verified.")
    if len(quotes) < len(eligible):
        warnings.append(
            f"Different or unknown purchase conditions for {key}; see evidence, not treated as corroboration."
        )
    return Selection(winner, key, quotes, evidence, reason), excluded


def anomaly_warnings(selected):
    if len(selected) < 3:
        return []
    med_price = median(s.station.price_per_gallon for s in selected)
    return [
        f"Price anomaly detected at {s.key} (${s.station.price_per_gallon}): unusually low compared to local median ${med_price:.2f}. Verify pump price before fueling."
        for s in selected
        if s.station.price_per_gallon < med_price * Decimal("0.65") or (med_price - s.station.price_per_gallon) > Decimal("2.50")
    ]


def select_prices(stations: list[Station], query: Search, now: datetime):
    selected, excluded, warnings, unknown_hours = [], 0, [], 0
    for key, records in group_stations(stations, query, now).items():
        if key in query.excluded_stations or any(matches_brand(r, query.excluded_brands) for r in records):
            excluded += len(records)
            continue
        selection, dropped = select_station(key, records, query, now, warnings)
        excluded += dropped
        if selection is None:
            continue
        if not any(r.open_now for r in records):
            unknown_hours += 1
        selected.append(selection)
    if unknown_hours and query.opening_policy == "exclude_closed":
        warnings.append(
            f"Opening status is unknown for {unknown_hours} eligible stations; confirm hours before driving."
        )
    warnings.extend(anomaly_warnings(selected))
    return selected, excluded, warnings


def comparable_prices(selection: Selection, now: datetime | None = None):
    """Deduplicate each source so repeated observations cannot masquerade as consensus."""
    per_source = {}
    for quote in selection.quotes:
        current = per_source.get(quote.source)
        if current is None or (quote.price_updated_at.timestamp() if quote.price_updated_at else 0) > (
            current.price_updated_at.timestamp() if current.price_updated_at else 0
        ):
            per_source[quote.source] = quote
    prices = [comparison_price(s) for s in per_source.values()]
    lower = min([*prices, selection.station.comparison_price_min or min(prices)])
    upper = max([*prices, selection.station.comparison_price_max or max(prices)])
    spread = max(prices) - min(prices)
    count = len({source_family(q.source) for q in per_source.values()})
    known_conditions = selection.station.payment_type != "unknown"
    known_times = all(s.price_updated_at for s in per_source.values())
    fresh_times = known_times and (
        now is None
        or all(0 <= (now - s.price_updated_at).total_seconds() <= 3600 for s in per_source.values())
    )
    agreement = (
        "conflicting" if spread > Decimal("0.05") else "single_source" if count < 2 else "consistent"
    )
    quality = (
        "disputed"
        if agreement == "conflicting" or upper-lower > Decimal("0.05")
        else "corroborated"
        if count >= 2 and known_conditions and fresh_times and lower == min(prices) and upper == max(prices)
        else "limited"
    )
    return lower, upper, spread, agreement, quality, count


def matches_brand(station: Station, brands: list[str]) -> bool:
    """Match whole brand words, supporting names without licensed brand metadata."""
    import re
    def words(value):
        return " ".join(re.findall(r"\w+", value.casefold()))
    name = f" {words(station.name)} "
    licensed = words(station.top_tier_brand or "")
    return any(words(brand) and (words(brand) == licensed or f" {words(brand)} " in name) for brand in brands)
