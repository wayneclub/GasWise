# State & License Plate Vehicle Lookup

> Status: current. Last updated: 2026-12-13.

`POST /v1/vehicles/plate` connects US state + license plate → VIN → NHTSA decode → EPA configuration. Two provider adapters are implemented:

1. `autozone` (anonymous HTTP, no upstream API key required; default in local/dev `.env.example`).
2. `vehicle_databases` (requires `GASWISE_VEHICLE_DATABASES_API_KEY`; not live-tested against real plates).

By default, `GASWISE_PLATE_LOOKUP_ENABLED=false`, `/v1/capabilities` reports `plate_lookup_enabled: false`, and `POST /v1/vehicles/plate` returns `503 plate_provider_not_configured` before any upstream call.

## API & Flow

`POST /v1/vehicles/plate` (Bearer authentication required):

```json
{
  "state": "CA",
  "plate": "PLATE123"
}
```

- `state` is required (50 US states + DC; case-normalized; never inferred from GPS).
- `plate` accepts 1–10 ASCII alphanumeric characters after stripping spaces and hyphens; plates with special symbols should use `/v1/vehicles/vin`.

Flow:

1. Query the configured plate provider for VIN and basic year/make/model.
2. Validate returned identity (reject missing VIN, malformed data, or mismatched state/plate echo when echoed by the provider).
3. Decode the VIN via NHTSA and cross-check year, make, and model against the EPA catalog.
4. Populate MPG and fuel recommendation only when a unique compatible EPA configuration is found; otherwise return `partial`, `needs_input`, `no_match`, or `unsupported` (confirming `needs_input` accepts the same state/plate plus `vehicle_id`).

Successful responses mask the plate to its last 2 characters (fully masked if 2 or fewer) and the VIN to its last 4 characters. Plate queries are sent in GasWise POST bodies and are not logged or persisted server-side.

## Provider Configurations

### AutoZone (`GASWISE_PLATE_LOOKUP_SOURCE=autozone`)

Uses `GET https://external-api.autozone.com/sls/b2c/product-discovery-product-data/v1/vehicles/search-by-vin-or-license-plate` with public web headers (`X-Requested-By: MF`, `sales-channel: AZRMFWEB`), stripping shared cookies, `Authorization`, and API keys and disabling redirects.

- Rejects multi-record responses or incomplete VIN/year/make/model; `404` or empty arrays return `no_match`; `401`/`403`/`429`/upstream errors do not retry or fall back.
- AutoZone does not echo the submitted plate/state, so responses include an explicit warning noting the absence of echo verification.
- Response preserves `source_make`, `source_model`, and `source_year`; unverified ACES IDs (`bodyNumDoorsId`, `driveTypeId`, `transmissionBaseId`) are never guessed as body/drivetrain/transmission facts.

### Vehicle Databases (`GASWISE_PLATE_LOOKUP_SOURCE=vehicle_databases`)

Uses [Vehicle Databases Plate Decode API](https://www.vehicledatabases.com/docs/api-documentation/plate-decode/) (`GET https://api.vehicledatabases.com/plate-decode/{plate}/{state}` with `x-authkey` header). Requires:

```dotenv
GASWISE_PLATE_LOOKUP_ENABLED=true
GASWISE_PLATE_LOOKUP_SOURCE=vehicle_databases
GASWISE_VEHICLE_DATABASES_API_KEY=<service-key>
GASWISE_API_TOKEN=<gaswise-token>
```

Each plate request performs at most one provider lookup without polling, retries, or fallback, and reports logical `plate_lookup`, `nhtsa_decode`, and `epa_lookup` counts.
