"""Build bounded lookup indexes and backend-calculated offline comparison cards."""
import hashlib
import re
import unicodedata
from datetime import UTC, datetime, timedelta

from gaswise.contracts.offline import OfflineSearchPack, OfflineStation
from gaswise.domain.pricing.comparison import comparison_price


def station_key(station):
    return station.canonical_id or f"{station.source}:{station.id}"


def search_tokens(value):
    text = ''.join(c for c in unicodedata.normalize('NFKD', value.lower()) if not unicodedata.combining(c))
    return re.findall(r'[^\W_]+', text, flags=re.UNICODE)


def comparison_orderings(rows, explicit=()):
    """One authoritative ordering; the browser only chooses a precomputed ordering."""
    keys = {
        'cost': lambda row: row.actual_fuel_cost,
        'time': lambda row: row.extra_travel_minutes,
        'price': lambda row: comparison_price(row.station),
    }
    return {name: [station_key(row.station) for row in sorted(rows,
        key=lambda row: (station_key(row.station) not in explicit, key(row)))] for name, key in keys.items()}


def build_offline_pack(snapshot, ranking, statuses):
    now = datetime.now(UTC)
    rows = ranking.results if ranking else []
    ranked = {station_key(row.station): row for row in rows}
    quotes = {}
    for quote in snapshot.stations:
        if quote.fuel_type != snapshot.query.fuel_type:
            continue
        quotes.setdefault(station_key(quote), quote)
    for row in rows:
        quotes[station_key(row.station)] = row.station
    # Existing backend strategy order leads; other known stations remain searchable without invented costs.
    ordered = list(ranked)
    inventory = {f'google_places:{item.place_id}': item for item in snapshot.inventory}
    remainder = {**inventory, **quotes}
    ordered.extend(key for key in sorted(remainder, key=lambda key: (remainder[key].name.lower(), key)) if key not in ranked)
    cheapest = min(rows, key=lambda row: row.actual_fuel_cost) if rows else None
    stations, index = [], {}
    for key in ordered[:250]:
        station = quotes.get(key) or inventory[key]
        row = ranked.get(key)
        quote = quotes.get(key)
        record = OfflineStation(
            key=key, name=station.name[:200], address=station.address[:400] if station.address else None,
            location=station.location,
            price_per_gallon=str(comparison_price(quote)) if quote else None,
            price_updated_at=quote.price_updated_at if quote else None,
            payment_type=quote.payment_type if quote else None,
            membership_required=quote.membership_required if quote else None,
            total_cost=str(row.actual_fuel_cost) if row else None,
            extra_travel_minutes=str(row.extra_travel_minutes) if row else None,
            additional_cost_vs_cheapest=str(row.actual_fuel_cost-cheapest.actual_fuel_cost) if row and cheapest else None,
            status=statuses.get(key, 'no_matching_fuel_price'),
            estimated_route=bool(row and row.route.source == 'straight_line_estimate'),
        )
        stations.append(record)
        words = set(search_tokens(f'{record.name} {record.address or ""} gas station gasoline fuel 加油站'))
        for word in sorted(words)[:32]:
            for prefix in {word, *(word[:length] for length in range(2, min(32, len(word)) + 1))}:
                values = index.setdefault(prefix, [])
                if key not in values:
                    values.append(key)
    # Only an opaque context marker is stored. Precise user origin/destination are not in the package.
    context = hashlib.sha256(snapshot.query.model_dump_json().encode()).hexdigest()
    return OfflineSearchPack(
        generated_at=now, expires_at=now+timedelta(hours=24), context_id=context,
        fuel_type=snapshot.query.fuel_type, gallons=str(snapshot.query.gallons),
        payment_type=snapshot.query.payment_type, trip_mode=snapshot.query.trip_mode,
        strategy=snapshot.query.strategy, reference_station_name=cheapest.station.name if cheapest else None,
        stations=stations, index=index,
    )
