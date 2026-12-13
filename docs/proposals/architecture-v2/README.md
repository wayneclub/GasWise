# Architecture V2 — Domain-first Modular Monolith

> Status: active work. Last updated: 2026-12-13.

Base commit: `5015bfa`. Scope: backend, frontend, data, runtime. This proposal is a **staged redesign**, not a rewrite: architecture, ownership and execution boundaries may change; validated algorithms, provider parsers, data, tests and privacy safeguards are kept and moved.

Current structure is owned by [../../architecture/core/service-architecture.md](../../architecture/core/service-architecture.md). This doc only describes the target and the work orders to get there.

## 1. Goals and non-goals

Goals (3–5 year horizon):

- New capability (provider, recommendation policy, background job, domain such as maintenance or EV) touches one module plus its registration, not five layers.
- Fact records, read models, derived results, caches and operational state are stored and owned separately.
- Background acquisition cannot starve interactive API traffic.
- Price correctness invariants are enforced in one domain, not per route or per UI.
- An agent can work inside one module with a small, test-enforced public surface.

Non-goals (until measurement justifies them): microservices, Kafka/RabbitMQ, Redis, Kubernetes, PostGIS, event sourcing, a rewrite in another language, a new frontend global store, a generic "energy" abstraction for EV.

## 2. Verified current problems

Each item below was checked against source at the base commit. Items from the external graph review that were not confirmed are listed as *to verify* in V2-00.

| # | Finding | Evidence |
| --- | --- | --- |
| P1 | One storage class owns every domain's persistence: base jobs, price history, payment history, vehicles, alert installations/watches/inbox, snapshot signing key, plus mixins for collection events, warm queries, hotspot coverage and station inventory. | `providers/storage/postgres.py` (901 lines, `PostgresPricingCache(CollectionEvents, WarmQueries, HotspotCoverage, StationInventory)`) |
| P2 | All background workers run inside the API process and event loop: shared-cache maintenance, smart alerts, base collection, inventory patrol, collection notifications, demand refresh, vehicle warmup. | `app/bootstrap.py` `run_in_background(...)` calls |
| P3 | Background workers depend on `SmartService` directly (`BaseCollection(smart)`, `InventoryPatrol(smart)`, `DemandQueryRefresh(smart)`), and `SmartService` carries mutable `base_collection` / `hot_refresh` attributes set by bootstrap. Acquisition is coupled to the interactive search service. | `app/bootstrap.py`, `services/pricing/smart.py` |
| P4 | Progressive search jobs live in process memory (`max_jobs=100`). A second API instance cannot serve a poll for a job started elsewhere. | `services/pricing/progressive.py` |
| P5 | Workers reach storage through a string-dispatched private call (`cache._db("configure_base_jobs", ...)`), bypassing the `cache_port.py` protocol. | `services/pricing/base_collection.py` |
| P6 | Signing key and alert authorization live behind the "pricing cache" name, so security-relevant state looks disposable. | `postgres.py` `snapshot_signing_key`, `create_alert_installation` |
| P7 | Frontend features are grouped by page (`decide/`, `my/`, `parts/`, `setup/`); reusable business components (vehicle switcher, station details, price history) live inside one page folder. | `frontend/src/features/*` |

Things that are already good and MUST be kept: the `contracts → domain → services → providers/api/app` direction and its tests (`tests/app/test_architecture.py`, `test_package_boundaries.py`); pure ranking (`domain/pricing/ranking.py`); source gate with coalescing, slots and circuit breakers; request budgets; acquisition context vars; signed snapshots; local-first identity vault; H3 cells.

## 3. Target architecture

### 3.1 Modules (bounded contexts)

| Module | Owns | Moves from |
| --- | --- | --- |
| `stations` | Canonical station id, provider crosswalk, inventory, open/closed evidence | `domain/pricing/identity.py`, `providers/storage/inventory.py`, `services/pricing/discovery.py`, station part of `source_merge.py` |
| `pricing` | Quote observations, latest-price read model, history, payment terms, price quality | `domain/pricing/{comparison,payment,grades,trend_analysis}.py`, `services/pricing/shared_cache.py`, history SQL |
| `trips` | Route estimates, detour distance/time, route cache | `domain/pricing/route_estimates.py`, route parts of `search.py`/`smart.py`, `providers/google/routes.py` |
| `recommendation` | Pure cost, ranking, strategies, explanations | `domain/pricing/{ranking,fuel,top_tier}.py` |
| `vehicles` | Catalog, VIN/plate, fuel spec, evidence | `domain/vehicles`, `services/vehicles`, `providers/vehicles`, vehicle SQL |
| `parts` | Part identity, cross-reference, fitment evidence | `providers/parts`, `contracts/parts.py`, `api/parts.py` |
| `alerts` | Installations, watches, policy, dedupe, delivery | `domain/pricing/alerts.py`, `services/pricing/alerts.py`, alert SQL, `providers/notifications` |
| `acquisition` | Collection plans, jobs, leases, budgets, source health, demand/hot refresh, patrol | `services/pricing/{base_collection,demand_refresh,hot_refresh,inventory_patrol,source_gate,circuit_breaker}.py`, `providers/storage/{request_budget,collection_events,hotspot_coverage}.py` |

Workflows (`workflows/smart_search`, `workflows/offline_pack`) compose modules; they own no tables.

### 3.2 Package layout

```text
backend/gaswise/
├── main.py
├── app/            # settings, bootstrap (composition root), runtime roles: api, worker
├── modules/<name>/
│   ├── public.py   # the ONLY import surface for other modules
│   ├── domain/     # pure rules, no I/O
│   ├── application/
│   ├── ports.py
│   ├── adapters/   # postgres/, providers/
│   └── api.py      # FastAPI router (optional)
├── workflows/
├── contracts/      # HTTP schemas (unchanged public OpenAPI)
├── infrastructure/ # db pool, http transports, provider runtime, scheduling, observability
└── shared/         # geo, units, clock, errors
```

Small modules MAY skip layers they do not need.

### 3.3 Dependency rules (test-enforced)

- A module MAY import another module only via `gaswise.modules.<other>.public`.
- `modules/*/domain` MUST NOT import FastAPI, asyncpg, httpx, `infrastructure`, `app`, or another module's non-public code.
- `application` MUST NOT run SQL against tables owned by another module.
- `infrastructure` and `shared` MUST NOT import `modules`, `workflows` or `app`.
- Only `app/` constructs adapters. No cycles between modules.

### 3.4 Data classes

| Class | Examples | Rule |
| --- | --- | --- |
| L1 fact records | Station identity, quote observations, vehicle/fitment evidence | Never dropped by cache maintenance |
| L2 read models | Latest valid price, daily stats, regional average | Rebuildable from L1; latest-price updated in the write transaction |
| L3 derived | Route cost, rankings, alert decisions | Computed, not stored long term |
| L4 ephemeral | Upstream responses, in-flight requests | Free to evict |
| Operational / security | Budgets, jobs, leases, subscriptions, signing keys | Owned by `acquisition` / `alerts` / `infrastructure.security`; never treated as cache |

Same PostgreSQL database and existing tables at first; ownership is introduced through per-module repositories. Schema-level moves come later and only with migration + rollback scripts.

### 3.5 Price correctness invariants (owned by `pricing.domain`)

A quote carries station, grade, payment terms, source, reported time and fetched time. Station existence MUST NOT imply a valid price. Re-fetching an old quote MUST NOT advance `price_updated_at`. Cash, credit and member prices MUST NOT be compared as one. Unknown, stale or conflicting quotes MUST NOT be presented as valid. History MUST NOT invent dates or values.

### 3.6 Smart search workflow

Stages: resolve context → read stations and latest prices → evaluate coverage/freshness → conditional acquisition (budget-gated) → routes → recommendation engine → deliver result with quality, coverage and signed snapshot. Recompute is dependency-aware: sort/time-value/payment changes only rerank; vehicle or destination changes refetch only what they invalidate. Existing `rerank` and snapshot behavior is the baseline.

### 3.7 Provider runtime

Capability ports instead of one provider interface: `StationDiscoveryPort`, `FuelQuotePort`, `RegionalPricePort`, `RouteProviderPort`, `VehicleCatalogPort`, `PartsCatalogPort`, `FitmentEvidencePort`. One execution runtime (budget, concurrency, single-flight, timeout, circuit breaker, backoff, telemetry) built by **consolidating** `SourceGate`, `CircuitBreaker`, `RequestBudget` and acquisition context — not a second parallel system. Per-source policies stay per-source.

### 3.8 Runtime roles

Same image, role chosen by setting: `api` (interactive) and `worker` (collection, refresh, patrol, alerts, notifications). Default deployment keeps a single combined role until V2-07 ships, so nothing changes in production by accident. Coordination stays in PostgreSQL (existing claim/lease rows). Multi-instance API is blocked on P4.

### 3.9 Frontend

```text
frontend/src/
├── app/       # providers, routing, layouts
├── pages/     # fuel, garage, parts, settings
├── widgets/   # station-details, price-history-chart, recommendation-board, refuel-log
├── features/  # search-fuel, select-vehicle, resolve-vin, watch-price, record-refuel, ...
├── entities/  # station, vehicle, quote, trip, part, refuel, profile, alert
└── shared/    # ui, api (generated client), storage, crypto, i18n, utils
```

Import direction: `app → pages → widgets → features → entities → shared`, enforced in `frontend/architecture.mjs`. IndexedDB schema, identity vault, encrypted backups and offline packs MUST stay compatible. No new global store; TanStack Query only if the existing client is shown to lack cancellation/dedupe/staleness.

### 3.10 Privacy

Private data (garage, vehicle identity, refuel log, preferences, home areas) stays local. Server may *process* trip endpoints and VINs but MUST NOT persist them into shared caches, job payloads, telemetry or error messages. Signed snapshots are integrity, not confidentiality. Signing keys MUST survive restarts.

## 4. Work packages

Each package is independently shippable and reversible (revert its commits), keeps public HTTP/OpenAPI unchanged unless stated, and is done only when its verification passes on `main`. After each package: fold shipped structure into `docs/architecture/`, update the Handover below.

Standard gate (every package): `npm run preflight` (or the backend + frontend commands in `AGENTS.md`) and `npm run docs:check`.

| ID | Package | Depends on | Status |
| --- | --- | --- | --- |
| V2-00 | Audit and baseline | — | todo |
| V2-01 | Module skeleton and architecture tests | 00 | todo |
| V2-02 | Split storage by ownership | 01 | todo |
| V2-03 | Stations and pricing modules, latest-price read model | 02 | todo |
| V2-04 | Acquisition module and unified provider runtime | 02 | todo |
| V2-05 | Smart search workflow and recommendation engine | 03, 04 | todo |
| V2-06 | Vehicles, parts, alerts modules | 02 | todo |
| V2-07 | Runtime role split (api / worker) and shared progressive jobs | 04 | todo |
| V2-08 | Frontend layer restructure | — | todo |
| V2-09 | Performance pass against baseline | 05, 07, 08 | todo |
| V2-10 | Extensibility proofs | 05, 06 | todo |
| V2-11 | Legacy removal and doc governance | all | todo |

### V2-00 Audit and baseline

- Confirm or reject the *to verify* items: duplicated responsibility between `search.py` and `smart.py`; `hot_refresh.py` vs `demand_refresh.py` overlap; which SQL runs per search; frontend cross-feature imports.
- Add golden fixtures: fixed station/quote/route inputs → recorded ranking and smart-result output (`backend/tests/golden/`).
- Add a baseline script under `scripts/` measuring, on fixtures with fake providers: warm search latency, rerank latency, SQL query count per search, upstream calls per search; frontend bundle size per route.
- Done when: golden tests pass at base commit; baseline numbers are recorded in this proposal's Handover (not in `architecture/`).

### V2-01 Module skeleton and architecture tests

- Create `modules/`, `workflows/`, `infrastructure/`, `shared/` packages and the rules in §3.3 as tests in `tests/app/test_architecture.py` (allow-list for legacy packages until removed).
- Move nothing behaviorally; at most move `shared` helpers (geo, clock).
- Done when: a deliberately bad import in a scratch test fails the suite; all existing tests pass.

### V2-02 Split storage by ownership

- Split `PostgresPricingCache` into repositories: `StationRepository`, `QuoteRepository`/`PriceHistoryRepository`, `AcquisitionRepository` (jobs, budgets, events, hotspots), `VehicleRepository`, `AlertRepository`, `SigningKeyStore`, all sharing one pool and a unit-of-work helper for multi-table transactions.
- Keep `PostgresPricingCache` as a thin facade delegating to them until callers migrate. Remove `_db("name", ...)` string dispatch (P5).
- No SQL schema change.
- Done when: integration tests against PostgreSQL pass unchanged; each repository has its own test file; facade has no logic.

### V2-03 Stations and pricing modules

- Move identity/inventory/discovery into `modules/stations`; comparison/payment/grades/trend/quality into `modules/pricing/domain`.
- Codify §3.5 invariants as pure tests.
- Introduce the latest-valid-price read path used by search; update it in the same transaction as quote writes.
- Done when: golden tests identical; invariant tests pass; search SQL count ≤ baseline.

### V2-04 Acquisition and provider runtime

- Move collection, demand/hot refresh, patrol, source gate, circuit breaker, budgets into `modules/acquisition`.
- Workers depend on acquisition ports (discover stations, fetch quotes), not on `SmartService` (P3). Remove `smart.base_collection` / `smart.hot_refresh` attributes.
- Define capability ports (§3.7); register adapters by capability in bootstrap.
- Merge `hot_refresh` and `demand_refresh` only if V2-00 shows overlap.
- Done when: budgets, leases and failure tests pass unchanged; upstream calls per search ≤ baseline; no import of `smart` from acquisition.

### V2-05 Smart search workflow

- Rebuild `SmartService` as `workflows/smart_search` with the stages in §3.6; `SearchService` route logic moves to `modules/trips`; ranking stays pure in `modules/recommendation`.
- Rerank paths must not call providers or acquisition.
- Done when: golden outputs identical; rerank P95 < 100 ms on fixture size; SSE/progressive events unchanged.

### V2-06 Vehicles, parts, alerts

- Move each into its module with its repository from V2-02. Parts: separate fitment evidence judgment (domain) from scraping adapters.
- Alerts: authorization checks stay token-hash based; add a cross-installation access test.
- Done when: module tests pass; no cross-module private imports.

### V2-07 Runtime roles

- `GASWISE_ROLE=all|api|worker` (default `all`). `api` starts no collectors; `worker` serves only health.
- Move progressive job state to PostgreSQL (or sticky routing documented as a deliberate choice) to fix P4.
- Update `compose.yaml` / `infra/` with an optional worker service; production change requires owner approval.
- Done when: role tests prove which loops start; API P95 under background load within 10% of idle on the baseline script.

### V2-08 Frontend restructure

- Introduce `app/pages/widgets/features/entities/shared` folders; move components per §3.9 in small batches (one widget or feature per commit).
- Extend `frontend/architecture.mjs` with layer direction rules.
- Route-level lazy loading for parts and garage.
- Done when: typecheck, lint, tests, gateway tests pass; IndexedDB migration tests pass; mobile + desktop visual check; main route JS ≤ baseline.

### V2-09 Performance pass

- Profile against V2-00 baseline under identical coverage and freshness. Fix only measured bottlenecks (EXPLAIN ANALYZE, indexes, batching, route reuse).
- Done when: results recorded; correctness golden tests unchanged.

### V2-10 Extensibility proofs

- A: fixture-backed test provider implementing `FuelQuotePort` — diff touches only adapter, registration, tests.
- B: a second recommendation policy — no changes in acquisition, storage or other policies.
- C: a new background job reusing budget, lease, cancellation and telemetry.
- Done when: each proof is a commit whose diff stays inside the allowed files (checked by review; the throwaway proofs may then be reverted).

### V2-11 Legacy removal

- Delete facades and allow-lists, old `services/`/`domain/`/`providers/` packages once empty; rewrite `docs/architecture/` for the new layout; delete this proposal.

## 5. Risks and rollback

- Every package is a set of commits on `main` that can be reverted alone; no package changes SQL schema except V2-07's optional job table (ships with a down migration).
- Browser storage: no IndexedDB schema change is planned; if one becomes necessary it ships with a versioned upgrade and a restore test from an old encrypted backup.
- Production deploys are never automatic; runtime split stays opt-in until the owner enables it.

## Coordination protocol

Any agent (Claude, Codex, Cursor, Antigravity) MAY resume this work from this file alone.

- One coordinator works through packages in table order; it splits a package into subtasks with disjoint file scopes and reviews every diff before committing.
- Subtasks MUST NOT commit, stash, reset or restore; the coordinator commits per package on `main`.
- A package flips to `done` in the table only after the standard gate passes; the Handover below is rewritten at every milestone (subtask landed, package committed, blocker hit).
- If a session stops mid-package: run `git status`, compare against the package's *Subtasks* list in the Handover, finish or discard only this package's uncommitted files.

## Handover

- Branch: `main`. Base commit: `5015bfa`. Proposal commit: `1522e2a`.
- Current package: **V2-00 in progress**.
- Subtasks (disjoint scopes):
  1. Audit of *to verify* items — read-only; result goes into §2 of this doc.
  2. Golden behavior tests — `backend/tests/golden/` only.
  3. Offline baseline script — `scripts/diagnostics/` + `scripts/README.md` only.
- Done: proposal; P1–P7 verified.
- Not done: V2-00 subtasks 1–3 not yet landed.
- Tests run: `npm run docs:check` (0 errors).
- Next action: if `backend/tests/golden/` or a baseline script exists uncommitted, run `cd backend && uv run pytest -q tests/golden` and the baseline script, review, then commit V2-00 and record the baseline JSON here.
