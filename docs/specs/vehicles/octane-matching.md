# Vehicle Octane Requirements & Station Matching

> Status: current. Last updated: 2026-12-13.

`required_octane` represents a US AKI **minimum threshold** (`station_rating >= threshold`), not exact equality (e.g., 93 AKI satisfies a 91 threshold). Gasoline vs. diesel compatibility is checked first.

## Manufacturer Rules & Verified Configurations

`backend/gaswise/domain/vehicles/requirements.py` holds sourced, exact-configuration OEM rules (year/make/model/engine/fuel). It is not a universal brand-wide octane database.

- **2018 Mercedes-Benz E400 Coupe / 4MATIC Coupe**: [2018 C238 COMAND Manual](https://static.oneweb.mercedes-benz.com/css-oom-assets/en-ca/pdf/mercedes-e-class-coupe-2018-september-c238-comand-operators-manual-1.pdf) lists `recommended_octane_aki=91`, `minimum_octane_aki=null` (refer to fuel filler flap), and `temporary_octane_aki=87` (temporary exception only, excluded from normal ranking).
- **2021 verified US configurations**:
  - C300 Sedan RWD (`43515`) / 4MATIC (`43348`): 27 combined MPG, minimum AKI unconfirmed (check flap), recommended 91, threshold 91.
  - X3 sDrive30i (`42849`, 27 MPG) / xDrive30i (`42899`, 25 MPG): minimum 89, recommended 91, threshold 89.
  - X3 M40i (`42900`, 23 MPG): minimum 89, recommended 93, threshold 89.
  - M4 Coupe (`43559`, 19 MPG) / M4 Competition (`43560`, 19 MPG): minimum 91, recommended 93, threshold 91.

Rules never cross-apply across different model years, body styles, or trims (e.g., M440i does not inherit M4 rules; X3 xDrive30e PHEV is unsupported). User-supplied `required_octane=93` raises the threshold, while `87` does not downgrade a higher OEM target.

## On-Demand Public Specification Assessment

When `GASWISE_VEHICLE_SPECIFICATIONS_ENABLED=true` (default) and no OEM rule exists, `POST /v1/vehicles/fuel-assessment` (and vehicle/VIN/plate endpoints) combines EPA fuel grade with bounded public specification reads from **Edmunds** (v3 `modelYears` + v5 `features-specs` JSON) and **Hertz Car Sales** (`getInventoryAndFacets` + JSON-LD/detail spec):

- Default transport `GASWISE_VEHICLE_SPECIFICATIONS_TRANSPORT=curl` uses `curl-cffi` Chrome TLS/HTTP profiles without a browser, JS execution, cookies, login, or API keys (max 4 MB/page, no redirects, 24h positive / 15m negative process-local cache).
- OEM numeric rules always take precedence. When absent and sources agree, US planning estimates use Regular=87, Midgrade=89, Premium=91 ([EIA Octane](https://www.eia.gov/energyexplained/gasoline/octane-in-depth.php)), marked `target_basis=specification_estimate` with `manufacturer_requirement_verified=false`.
- EPA Regular + Edmunds `premium recommended` keeps Regular (recommended is not required). Conflicting `required` grades fail automatic ranking with `vehicle_fuel_specification_conflict` until the user selects fuel/AKI explicitly.

## Station Region & Regional Grade Inference

1. Explicit station `octane` takes precedence.
2. Otherwise infer from station state/address, falling back to `current_state` (never guessed from lat/lng).
3. California uses [CEC Petroleum Watch](https://www.energy.ca.gov/sites/default/files/2025-05/2021-10_Petroleum_Watch_ada.pdf) typical grades (Regular 87, Midgrade 89, Premium 91). Other US states use conservative [EIA national ranges](https://www.eia.gov/tools/glossary/index.php?id=Gasoline) (Regular 85–87, Midgrade 88–90, Premium 91–94), evaluated at the **lower bound** (so estimated Premium 91–94 does not pass a 93 AKI threshold).
4. Estimates populate `station.octane_inference` with `station_verified=false` without altering `station.octane`.
5. `octane_policy=regional_estimate` (default) includes sourced regional estimates with a warning; `verified_only` requires pump-verified numeric octane. Both can be switched in `/v1/smart/rerank` with zero upstream calls.
