# Architecture V2 — Frontend layers and state ownership

> Status: active work. Last updated: 2026-12-13.

Part of [Architecture V2](README.md). Evidence paths are relative to `frontend/src/` at commit `ac890c8`.

## 1. Verified current state

| Concern | Today | Problem |
| --- | --- | --- |
| Preferences, current vehicle, garage | One `useState` in `usePrefs()` (`lib/prefs.ts:137`), localStorage `gaswise.prefs.v1`, created in `App.tsx`, prop-drilled through `ServiceTabs.tsx` | Single owner (good). The rule "empty garage → `[prefs.vehicle]`" is re-implemented in `ServiceTabs.tsx:90`, `features/my/GarageSection.tsx:27`, `features/decide/SearchContext.tsx:46` although `normalizePrefs` already applies it |
| Active vehicle identity | Identity vault keeps its own `active` slot (`lib/identityVault.ts:111,125`) beside `prefs.vehicle` | Two notions of "active vehicle" |
| MPG fallback | `prefs.vehicle?.combinedMpg ?? prefs.mpg ?? 25` in `Decide.tsx:79`, `LifeZones.tsx:87`; `RefuelLog.tsx:38` falls back to `0` | Divergent business rule |
| Search session | `useFuelSession` (`lib/session.ts:148`), sessionStorage `gaswise.fuel-session.v1` | Owner is fine; stale-response protection relies on every path aborting first (no sequence id) |
| Local persistence | Separate IndexedDB DBs: favorites, fuel-assistant, lifezones, alerts (v2), offline-search, profile, private (vault) | Several `onupgradeneeded` handlers create stores without `contains`/`oldVersion` guards; only the vault handles `onversionchange` |
| Encrypted backup | Envelope `version: 1`, PBKDF2 310k; import rejects any other version or iteration count (`lib/localProfile.ts:135`) | Format cannot evolve without breaking old backups; alerts and offline packs are not included |
| API client | Single `post<T>` (`api/client.ts:30`), abort + 65 s timeout; no dedupe, no cache | Adequate; do not add a server-state library unless a measured need appears |
| Recommendation logic | `lib/recommend.ts` consumes backend rankings but adds confidence, a 24 h staleness rule and priority→strategy mapping | Business policy that can drift from backend freshness rules |
| Boundaries | `frontend/architecture.mjs` checks only escape-from-frontend and cycles | No layer rules; peer features import each other |

Peer-feature coupling (the real P7): decide→my (`GarageVehicleSwitcher`), decide→setup (`LocationSearch`), parts→setup/my (`IdentityFields`, `VehicleThumbnail`, `GarageVehicleSwitcher`), my→setup (`LifeZones`, `PrivacyProfile`, `IdentityFields`, `VehiclePicker`), my→decide (`PriceHistory`, `TopTierBadge`), setup→decide (`TopTierBadge`), setup↔my (`setup/FuelAssistant.tsx` re-exports `my/RefuelLog`). `App.tsx → Setup/ServiceTabs` and `ServiceTabs → Decide/Parts/MyPage/PreferencesForm` are **legitimate composition** and are not violations.

## 2. Target layers

`app → pages → widgets → features → entities → shared`. A layer MAY import any lower layer directly (no forced pass-through). Same-layer slices MUST NOT import each other; cross-slice capability goes down into an entity or up into a widget/page that composes both. Each slice exposes an `index.ts` public surface; deep imports into another slice are forbidden. `shared/` MUST NOT contain GasWise business rules.

| Current | Target |
| --- | --- |
| `GarageVehicleSwitcher`, `VehiclePicker` | `features/select-vehicle` |
| `VehicleThumbnail`, vehicle style/photo | `entities/vehicle/ui` |
| `IdentityFields` | `features/resolve-vehicle-identity` |
| `LocationSearch` | `features/select-location` |
| `StationDetails`, `TopTierBadge` | `widgets/station-details`, `entities/station/ui` |
| `PriceHistory`, `MultiStationPriceChart` | `widgets/price-history-chart` |
| `RefuelLog` | `widgets/refuel-log` over `entities/refuel` |
| `lib/prefs.ts` | `entities/profile` (model + storage) |
| `lib/fuelAssistant.ts` | `entities/refuel` (storage) + `features/fuel-assistant` (prediction) |
| `lib/recommend.ts` | `entities/recommendation` (presentation of backend output only) |
| `Button`, `Select`, i18n, crypto, api client | `shared/*` |

## 3. State ownership

| State | Single owner | Rule |
| --- | --- | --- |
| Garage, current vehicle, preferences | `entities/profile` | One `effectiveGarage()` and one `vehicleMpg()` helper; delete the copies listed in §1 |
| Active identity (VIN/plate) | `entities/vehicle` identity vault, keyed by vehicle id | Vault `active` slot is derived from `prefs.vehicle.id`, never set independently |
| Search inputs, snapshot, progressive phase | `features/search-fuel` session model | Add a monotonically increasing request sequence; a response with an older sequence is dropped even if abort was missed |
| Server responses | Callers via `shared/api` | Keep the current client; introduce a server-state library only with evidence (dedupe/caching need) |
| Favorites, refuels, life zones, alerts, offline packs | Their entity storage module | Each owns its IndexedDB DB, version, upgrade handler and backup participation |
| Modal / drawer / tab | Owning page or feature | Never global |

Freshness and confidence thresholds MUST come from backend output (`price_age`, quality flags) rather than a separate frontend constant; `recommend.ts` keeps only presentation. If an offline calculation is required, it uses a versioned input contract with shared test vectors.

## 4. Persistence compatibility rules

- Every IndexedDB upgrade handler MUST branch on `oldVersion` and guard store creation; every DB SHOULD handle `onversionchange`.
- Backup import MUST accept every previously exported version (v1 forever); a v2 envelope MAY add alerts and offline packs. KDF parameters are read from the envelope, not required to equal the current default.
- No DB is renamed or merged in V2; relocation is code-only. A test loads fixtures captured from the current schema and asserts round-trip.

## 5. Enforcement

Extend `frontend/architecture.mjs` with layer direction, same-layer isolation and public-surface rules, starting with an explicit allow-list of the current peer imports above; the allow-list only shrinks.

## 6. Acceptance

- Typecheck, lint, unit, integration and gateway tests pass; architecture check has an empty allow-list at the end of V2-08.
- Restore test: a v1 backup and fixtures of every current IndexedDB DB load without loss.
- Mobile (375 px) and desktop visual checks of Decide, Parts, My.
- Main route gzip JS ≤ V2-00 baseline (Decide 24,958 B; MyPage 26,024 B).
- Frontend extension proof (V2-10): a new feature reusing select-vehicle, select-location and station entities with no edits to unrelated features.
