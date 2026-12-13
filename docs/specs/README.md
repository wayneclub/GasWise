# Product Specs Index

> Status: current index of shipped behavior. Last updated: 2026-12-13.

This folder owns **current shipped product behavior** (one doc per feature).

## Pricing & Recommendations

- [Backend design & cost model](pricing/backend-design.md) — Cost formulas, strategies, break-even, freshness, opening status, and SSE streams
- [Smart search](pricing/smart-search.md) — Economical smart search, reranking, and upstream call budgeting
- [Price history](pricing/price-history.md) — Multi-station price history and trend tracking
- [Intelligent fueling assistant](pricing/intelligent-fueling-assistant.md) — Fuel timing assistant and refuel recommendations
- [Smart alerts & price watches](pricing/smart-alerts.md) — Web Push installations, need-state, station watches, and alert inbox
- [Fuel consumption research](pricing/fuel-consumption-research.md) — `distance_fuel_balance_v1` and calibration rules
- [Top Tier](pricing/top-tier.md) — Top Tier station matching and brand rules
- [Card rewards and fees](pricing/card-rewards-and-fees.md) — Cash/credit and payment reward modeling

## Price & Route Providers

- [Price source integration](providers/price-source-integration.md) — Normalized feed contract and `GASWISE_PRICE_SOURCES`
- [GasBuddy integration](providers/gasbuddy-integration.md) — HTTP/2 SearchPrices adapter and brand dropdown
- [Waze integration](providers/waze-integration.md) — Waze HTTP prices and session lifecycle
- [Google integration](providers/google-integration.md) — Official Google Places/Routes integration
- [Google Maps web](providers/google-maps-web.md) — Maps website discovery adapter
- [Google Maps web routes](providers/google-maps-web-routes.md) — Maps website routing adapter
- [AAA API research](providers/aaa-api-research.md) — AAA regional averages endpoint

## Vehicles & Fuel Assessment

- [Vehicle fuel baseline](vehicles/vehicle-fuel-baseline.md) — EPA vehicle selection and fuel grade baseline
- [VIN selection](vehicles/vin-selection.md) — NHTSA VIN decoding and EPA cross-matching
- [Plate selection](vehicles/plate-selection.md) — State/plate to VIN/EPA resolution
- [Octane matching](vehicles/octane-matching.md) — AKI ratings and regional grade estimates
- [US popular vehicle validation set](vehicles/us-popular-vehicle-validation-set.md) — Popular vehicle catalog and validation criteria

## Parts & Fitment

- [Parts fitment](vehicles/parts-fitment.md) — Parts search, interchange, and fitment verification

## System & Locations

- [System capabilities, locations & source status](platform/system-and-locations.md) — `/healthz`, `/v1/capabilities`, `/v1/locations/resolve`, and source collection status
