# Frontend Product Plan & Architecture

> Status: current. Last updated: 2026-12-13.

## Shipped Navigation & Scope

The current frontend (`frontend/src/ServiceTabs.tsx`) ships three lazy-loaded tabs — **Fuel** (`Decide`), **Parts** (`Parts`), and **My** (`MyPage`: garage, refuel log, smart fuel advisor, favorite stations, multi-station price chart) — plus a full **Settings** view (`all` / `alerts` for Smart Alerts) and six locales (`en`, `es`, `ja`, `ko`, `zh-CN`, `zh-TW`).

## Backend Alignment Summary

| Capability | Backend Status | Frontend Integration |
| --- | --- | --- |
| Round-trip / on-route detour | `trip_mode=round_trip` / `on_route` (`D_via - D_original`) | Both modes supported in Fuel / Settings |
| Detour time & distance | `extra_travel_minutes`, `detour_miles` | Displayed on station cards |
| Break-even gallons | `RankedStation.break_even` (fuel-only & time-inclusive vs. fastest station) | Shown in station cost breakdown |
| Strategy boards | `ranking.recommendations` (`best_value`, `cheapest_overall`, `fastest_stop`, `on_my_route`) | Consumed directly without client re-sorting |
| Time value (`C + λT`) | `time_value_per_hour` (`0` default) | Presets: Money (`0`), Balanced (`15`), Time (`30` USD/h) |
| Hard filters | `memberships`, `payment_type`, `required_octane`, `max_price_age_minutes`, `opening_policy` | Configured in Settings |
| Two-stage + rerank | `/v1/smart/search`, `/v1/smart/routes`, `/v1/smart/rerank` (zero upstream calls) | Volume/preference edits call `/v1/smart/rerank` |
| Vehicle MPG & Parts | `/v1/vehicles/*`, `/v1/parts/*` | Integrated in Garage, Onboarding, and Parts tab |
| Navigation deep links | Coordinates and station metadata | Generates Google Maps, Apple Maps, and Waze links |

## Tech Stack & Invariants

| Layer | Choice | Notes |
| --- | --- | --- |
| Build | Vite + React 19 + TypeScript | Independently buildable (`frontend/package.json`) |
| Styling | Tailwind CSS v4 | Design tokens and Liquid Glass rules in `frontend/src/index.css` |
| API types | `openapi-typescript` from `contracts/openapi.json` | Generated into `frontend/src/api/schema.d.ts` |
| Client state | Origin-local `localStorage` + IndexedDB | Encrypted vehicle identity vault; no server-side profile |
| Gateway | Node HTTP gateway (`frontend/server.mjs`) | Injects `Authorization` server-side; enforces rate limits & gzip |

- Money values are Decimal strings from the backend: format for display only, never recalculate in floating point; use `/v1/smart/rerank` for cost changes.
- Root app composition imports down through `pages`, `widgets`, `features`, `entities` and `shared`. Layers may be skipped. Import another slice through its public `index.ts` only. The architecture check rejects peer slices, upward imports, private paths and cycles including type-only edges. Only `shared/api` reads the generated schema.
- Fuel defers comparison and nearby lists until a result exists. Station details load on open and My loads the history chart for saved stations. Each lazy panel has a local loading and retry boundary.
- The headline uses backend decision status, freshness and comparison quality. Coverage counts describe incomplete results without a separate station-count threshold.
- For visual design rules and Liquid Glass material boundaries, see [frontend-design.md](frontend-design.md).
- For weak-network polling, compression, and offline shell caching, see [weak-network-performance.md](weak-network-performance.md).
