# Automatic Vehicle Fuel-Economy Baseline

> Status: current. Last updated: 2026-12-13.

GasWise integrates the official FuelEconomy.gov EPA/DOE vehicle catalog. Selecting a year, make, model, and configuration supplies `vehicle_id` to search requests without manual MPG or refuel-log entry.

## Text Resolution & Auto-Selected Fuel Grade

- `POST /v1/vehicles/vin` decodes a VIN and matches it to an EPA configuration, automatically populating MPG and fuel grade when unique; see [VIN decoding and validation](vin-selection.md).
- `POST /v1/vehicles/plate` resolves state + plate → VIN → EPA configuration; when `GASWISE_PLATE_LOOKUP_ENABLED=true`, it supports the anonymous AutoZone HTTP source (`GASWISE_PLATE_LOOKUP_SOURCE=autozone`, no API key required) or `vehicle_databases` with a service key; see [plate lookup](plate-selection.md).
- `POST /v1/vehicles/resolve` accepts free-text queries (e.g., `{"text":"2018 benz e400"}`) against the official EPA catalog (not LLM guessing), supporting common brand aliases (`benz`, `Mercedes-Benz`, `mb`), case/punctuation/full-width normalization, and close-spelling suggestions without silently substituting model numbers (e.g., `E499` never becomes `E400`; `E400` excludes `E4000`).

When configuration details are ambiguous, `status: "needs_input"` returns `question`, `answer_field`, `choices[{value,label}]`, `selection`, and `missing_fields`. Callers pass `selection` plus the chosen answer field (`year`, `make`, `model`, `body_style`, `drivetrain`, `catalog_model`, `option_vehicle_id`) back to `/v1/vehicles/resolve`:

```json
{"text":"2018 benz e400","body_style":"coupe","drivetrain":"4matic"}
```

Empty requests (`{}` or `{"text":""}`) step through `year` → `make` → `model` → configuration. Unlabeled body styles are marked as unspecified rather than assumed to be Sedan; nonexistent configurations return `no_match`.

Successful resolution returns `status: "resolved"`, `vehicle`, and `fuel_recommendation` (e.g., 2018 E400 Coupe RWD `38902` / 4MATIC `38903`, Premium Gasoline, 22 combined MPG). Passing `vehicle.id` to search requests omits `fuel_type` to auto-select `regular` / `midgrade` / `premium` / `diesel`; explicit `fuel_type` overrides remain supported, while gasoline/diesel mismatches are rejected.

EPA fuel descriptions are catalog baselines, not verified manufacturer minimum octane guarantees (`octane_aki: null`, `manufacturer_requirement_verified: false` unless manufacturer rules apply). Contract reference: [FuelEconomy.gov Web Services](https://www.fueleconomy.gov/feg/ws/index.shtml).

## Cascading Menu Flow

All GET endpoints require GasWise Bearer authentication:

1. `/v1/vehicles/years`
2. `/v1/vehicles/makes?year=2012`
3. `/v1/vehicles/models?year=2012&make=Honda`
4. `/v1/vehicles/options?year=2012&make=Honda&model=Fit`
5. `/v1/vehicles/31819`

Menus return `items[{text,value}]` where the leaf `value` is the EPA `vehicle_id`. Variants with different engines, transmissions, or drivetrains remain distinct. Only single-fuel gasoline, diesel, and non-plug-in gasoline HEV are supported; EV/PHEV, dual-fuel, and unsupported powertrains return `vehicle_powertrain_not_supported` (MPGe is never used). The backend does not store user accounts or personal garages.

## Search & Rerank Precedence

Fuel-economy baseline precedence:

1. Explicit full-to-full `fuel_cycles` records.
2. Explicit `mpg` override.
3. Selected vehicle EPA **combined MPG**.
4. Legacy fallback of `20` MPG with an explicit warning when neither vehicle nor override is supplied.

Vehicle lookup and fuel-compatibility checks run before price or route acquisition; lookup failures never silently fall back to `20` MPG. In `/v1/smart/rerank`, `options.mpg: null` restores the EPA baseline and `fuel_cycles: []` clears calibration; changing `vehicle_id` requires a new search.

## Caching, Cost & Precision Boundaries

- Official EPA catalog lookups use no Google API key, polling, or automatic retries.
- Menu and vehicle metadata are cached in process memory for 24 hours (max 128 successful entries; cleared on restart; failures are not cached).
- `upstream_calls.vehicle_catalog_lookup` counts logical catalog lookups (`0` on rerank).
- EPA MPG is a standardized baseline, not a route-specific measurement; no invented grade, A/C, idle, or weather correction is applied.
