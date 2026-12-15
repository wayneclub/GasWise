"""Durable public station identities and coarse survey cells; no visitor identity."""
import json
import math
from datetime import UTC, datetime

STATION_DETAIL_KEYS = (
    "opening_status",
    "opening_hours",
    "opening_hours_text",
    "opening_status_checked_at",
    "services",
    "source_url",
)


def station_metadata(quote):
    """Provider coordinates and station facts; Google Maps remains the master record."""
    metadata = {key: quote[key] for key in ("name", "address") if quote.get(key) is not None}
    details = quote.get("details") if isinstance(quote.get("details"), dict) else {}
    location = quote.get("location")
    if isinstance(location, dict):
        lat, lng = location.get("lat"), location.get("lng")
        if (
            isinstance(lat, int | float) and not isinstance(lat, bool)
            and isinstance(lng, int | float) and not isinstance(lng, bool)
            and -90 <= lat <= 90 and -180 <= lng <= 180
            and (lat, lng) != (0, 0)
        ):
            metadata["location"] = {"lat": lat, "lng": lng}
            metadata["location_source"] = details.get("location_source") or quote.get("source", "unknown")
    for key in ("rating", "review_count", "rating_source", "open_now", "business_status"):
        if quote.get(key) is not None:
            metadata[key] = quote[key]
    for key in STATION_DETAIL_KEYS:
        value = details.get(key)
        if value not in (None, [], {}):
            metadata[key] = value
    return metadata


def station_attributes(quote):
    """History attributes include hours/status so later changes are retained."""
    attributes = {
        key: quote.get(key)
        for key in (
            "name", "address", "location", "membership_required", "octane", "currency", "unit",
            "rating", "review_count", "rating_source", "open_now", "business_status",
        )
    }
    details = quote.get("details") if isinstance(quote.get("details"), dict) else {}
    if quote.get("location") is not None:
        attributes["location_source"] = details.get("location_source") or quote.get("source", "unknown")
    for key in STATION_DETAIL_KEYS:
        value = details.get(key)
        if value not in (None, [], {}):
            attributes[key] = value
    return attributes


def station_checked_at(metadata, fallback):
    """Provider status-check time, or the fetch time when the provider did not send one."""
    value = metadata.get("opening_status_checked_at")
    if isinstance(value, datetime):
        checked = value
    elif isinstance(value, str):
        try:
            checked = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return fallback
    else:
        return fallback
    return checked.replace(tzinfo=UTC) if checked.tzinfo is None else checked


class StationInventory:
    def __init__(self, pool, *, public_quotes, parse_point, distance_meters):
        self.pool = pool
        self.public_quotes = public_quotes
        self.parse_point = parse_point
        self.distance_meters = distance_meters

    async def resolve_alias(self, canonical_id: str) -> str:
        return await self.pool.fetchval(
            "SELECT canonical_id FROM gaswise.station_aliases WHERE alias_id=$1", canonical_id
        ) or canonical_id

    async def merge_alias(self, alias_id: str, canonical_id: str) -> str:
        """Flatten a merge in one transaction. Never rewrite station or quote history."""
        if not alias_id or not canonical_id or alias_id == canonical_id:
            raise ValueError("Invalid station alias")
        async with self.pool.acquire() as connection, connection.transaction():
            # Merges are rare. Serialize writers even for ids with no row to lock.
            # Ordinary station reads and observation writes remain independent.
            await connection.execute("LOCK TABLE gaswise.station_aliases IN SHARE ROW EXCLUSIVE MODE")
            target = await connection.fetchval(
                "SELECT canonical_id FROM gaswise.station_aliases WHERE alias_id=$1 FOR UPDATE", canonical_id
            ) or canonical_id
            if target == alias_id:
                raise ValueError("Station alias cycle")
            await connection.execute(
                "UPDATE gaswise.station_aliases SET canonical_id=$2 WHERE canonical_id=$1", alias_id, target
            )
            await connection.execute("""
                INSERT INTO gaswise.station_aliases(alias_id, canonical_id) VALUES($1, $2)
                ON CONFLICT(alias_id) DO UPDATE SET canonical_id=EXCLUDED.canonical_id
            """, alias_id, target)
            return target

    async def remember_inventory(self, connection, source, payload, checked_at):
        rows = {}
        for quote in self.public_quotes(payload):
            if not quote.get('location'):
                continue
            stamp = datetime.fromisoformat(quote['fetched_at'].replace('Z', '+00:00'))
            metadata = {k: quote[k] for k in ('name', 'address', 'location', 'open_now', 'business_status') if quote.get(k) is not None}
            metadata['location_source'] = quote.get('details', {}).get('location_source', quote['source'])
            rows[(quote['source'], str(quote['id']))] = (quote['source'], str(quote['id']), quote.get('canonical_id'), json.dumps(metadata), stamp)
        inventory = payload.get('inventory', []) if isinstance(payload, dict) else []
        for item in inventory:
            if item.get('discovery_state', 'observed') != 'observed':
                continue
            metadata = {k: item[k] for k in ('name', 'address', 'location', 'open_now', 'business_status', 'rating', 'review_count', 'rating_source') if item.get(k) is not None}
            metadata['location_source'] = 'google_maps_web'
            identifier = 'google_maps_web:' + item['place_id']
            rows[('google_maps_web', identifier)] = ('google_maps_web', identifier, 'google_places:' + item['place_id'], json.dumps(metadata),
                datetime.fromisoformat(item['last_seen_at'].replace('Z', '+00:00')) if item.get('last_seen_at') else checked_at)
        await self.upsert_stations(connection, list(rows.values()))
        if isinstance(payload, dict) and payload.get('survey_cell'):
            ids = sorted({item['place_id'] for item in inventory})
            await connection.execute("""
                INSERT INTO gaswise.discovery_cells(source,cell_id,radius_meters,checked_at,station_ids,capped)
                VALUES($1,$2,$3,$4,$5::jsonb,$6)
                ON CONFLICT(source,cell_id,radius_meters) DO UPDATE SET
                    checked_at=GREATEST(discovery_cells.checked_at,EXCLUDED.checked_at),
                    station_ids=EXCLUDED.station_ids,capped=EXCLUDED.capped,
                    observations=discovery_cells.observations+1
                WHERE EXCLUDED.checked_at>discovery_cells.checked_at
            """, source, payload['survey_cell'], payload['survey_radius_meters'], checked_at,
                json.dumps(ids), payload.get('candidate_count', 0) >= 15)

    async def nearby_inventory(self, origin, radius):
        latitude = radius / 110000
        longitude = latitude / max(.1, math.cos(math.radians(origin.lat)))
        rows = await self.pool.fetch("""
            SELECT source,station_id,COALESCE(a.canonical_id,s.canonical_id) AS canonical_id,metadata,seen_at
            FROM gaswise.stations s LEFT JOIN gaswise.station_aliases a ON a.alias_id=s.canonical_id
            WHERE seen_at>now()-interval '90 days' AND metadata?'location'
                AND COALESCE(metadata->>'business_status','')<>'permanently_closed'
                AND (metadata->'location'->>'lat')::float BETWEEN $1 AND $2
                AND (metadata->'location'->>'lng')::float BETWEEN $3 AND $4
            ORDER BY seen_at DESC LIMIT 2500
        """, origin.lat-latitude, origin.lat+latitude, origin.lng-longitude, origin.lng+longitude)
        result = []
        for row in rows:
            metadata = json.loads(row['metadata'])
            point = self.parse_point(metadata['location'])
            if self.distance_meters(origin, point) <= radius:
                result.append(dict(source=row['source'], station_id=row['station_id'], canonical_id=row['canonical_id'],
                                   name=metadata.get('name', ''), address=metadata.get('address'),
                                   location=point.model_dump(), last_seen_at=row['seen_at'].isoformat()))
        return result

    async def upsert_stations(self, connection, stations):
        if not stations:
            return
        await connection.executemany("""
                INSERT INTO gaswise.stations (source, station_id, canonical_id, metadata, seen_at)
                VALUES ($1,$2,$3,$4::jsonb,$5) ON CONFLICT (source,station_id) DO UPDATE
                SET canonical_id=CASE
                        WHEN (
                            COALESCE(stations.metadata->>'location_source', stations.source) IN ('google_maps_web','google_places')
                            OR (stations.metadata->>'location_source' IS NULL AND stations.canonical_id LIKE 'google_places:%')
                        )
                             AND COALESCE(EXCLUDED.metadata->>'location_source', '') NOT IN ('google_maps_web','google_places')
                        THEN stations.canonical_id
                        ELSE COALESCE(EXCLUDED.canonical_id, stations.canonical_id)
                    END,
                    metadata=CASE
                        WHEN EXCLUDED.seen_at < stations.seen_at THEN stations.metadata
                        WHEN (
                            COALESCE(stations.metadata->>'location_source', stations.source) IN ('google_maps_web','google_places')
                            OR (stations.metadata->>'location_source' IS NULL AND stations.canonical_id LIKE 'google_places:%')
                        )
                             AND COALESCE(EXCLUDED.metadata->>'location_source', '') NOT IN ('google_maps_web','google_places')
                        THEN EXCLUDED.metadata || stations.metadata
                        ELSE stations.metadata || EXCLUDED.metadata
                    END,
                    seen_at=GREATEST(stations.seen_at, EXCLUDED.seen_at)
                WHERE stations.metadata IS DISTINCT FROM EXCLUDED.metadata
                   OR EXCLUDED.canonical_id IS NOT NULL AND stations.canonical_id IS DISTINCT FROM EXCLUDED.canonical_id
                   OR EXCLUDED.seen_at > stations.seen_at
            """, stations)

    async def mappings(self, source, ids):
        rows = await self.pool.fetch("""
            SELECT station_id, COALESCE(a.canonical_id,s.canonical_id) AS canonical_id
            FROM gaswise.stations s LEFT JOIN gaswise.station_aliases a ON a.alias_id=s.canonical_id
            WHERE source=$1 AND station_id=ANY($2::text[])
                AND COALESCE(a.canonical_id,s.canonical_id) LIKE 'google_places:%'
        """, source, ids)
        return {row["station_id"]: row["canonical_id"] for row in rows}

    async def cleanup(self):
        await self.pool.execute("DELETE FROM gaswise.discovery_cells WHERE checked_at<now()-interval '90 days'")
