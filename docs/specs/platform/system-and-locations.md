# System Capabilities, Locations & Source Status

> Status: current. Last updated: 2026-12-13.

## Health & Capabilities

- `GET /healthz` (`backend/gaswise/api/system.py`): unauthenticated liveness check returning `{ "status": "ok", "mode": settings.mode }`.
- `GET /v1/capabilities` (`backend/gaswise/api/system.py`): authenticated capability discovery reporting active `mode`, `routing_source`, `smart_inventory_source`, `vehicle_specifications_enabled` / `transport`, `plate_lookup_enabled` / `source`, `waze_prices_enabled`, `google_prices_enabled`, `top_tier_list_origin` / `modified_at`, `smart_snapshot_lifetime_seconds` (`600`), and `smart_rerank_upstream_calls` (`0`).

## Bounded Location Resolution

- `POST /v1/locations/resolve` (`backend/gaswise/api/locations.py`): resolves address, place-name, or US ZIP queries (`text` 2–200 chars, optional `locale`) via Google Maps website search (`source: "google_maps_web"`).
- Non-US results return empty `candidates` with `reason: "unsupported_area"`.
- Missing provider configuration or upstream `ProviderError` returns `503`; malformed upstream payloads return `502 location_invalid_response`.
- Queries are not persisted to disk; no autocomplete or automatic paid Places fallback is used.

## Source Refresh & Collection Status

- `GET /v1/sources/refresh-status` (`backend/gaswise/api/sources.py`): returns hot-refresh status (`{ "enabled": false }` when disabled) and `base_collection` status when enabled.
- `GET /v1/sources/collection-report` (`backend/gaswise/api/sources.py`): aggregates shared pricing cache collection metrics over `hours` (default `24`, range `1–2160`); returns `503 shared_pricing_cache_unavailable` when the shared cache is not configured.
