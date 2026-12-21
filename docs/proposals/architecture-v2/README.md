# Architecture V2 — Domain-first Modular Monolith

> Status: active work. Last updated: 2026-12-15.

Base commit: `5015bfa`. Scope: backend, frontend, data, runtime. This is a **staged redesign**, not a rewrite: module boundaries, data ownership and execution boundaries change; validated algorithms, provider parsers, data, tests and privacy safeguards are kept and moved.

Current structure is owned by [../../architecture/core/service-architecture.md](../../architecture/core/service-architecture.md). This proposal describes only the target and the work orders. Revision 2 (2026-12-13) incorporates an external design review; every finding was re-checked against source before inclusion.

| Doc | Owns |
| --- | --- |
| This file | Goals, verified problems, modules, contracts, work packages, rollback, coordination, handover |
| [data.md](data.md) | Table ownership, transactions, pricing pipeline, cache spec, migrations |
| [runtime.md](runtime.md) | Acquisition vs provider runtime, process-local state, roles, search lifecycle, privacy, observability, deployment |
| [frontend.md](frontend.md) | Frontend layers, state ownership, persistence compatibility |

## 1. Goals and non-goals

Goals (3–5 year horizon): a new provider, recommendation policy, background job or domain touches one module plus registration; facts, read models, derived results, caches and operational state are owned separately; background acquisition cannot starve interactive traffic; price-correctness invariants live in one domain; an agent can work inside one module behind a small, test-enforced surface.

Non-goals until measurement justifies them: microservices, Kafka/RabbitMQ, Redis, Kubernetes, PostGIS, event sourcing, a language rewrite, a new frontend global store, a generic "energy" abstraction for EV, a generic plugin framework.

## 2. Verified current problems

All items verified against source at `ac890c8`; evidence in the linked spec.

| # | Finding | Evidence |
| --- | --- | --- |
| P1 | `PostgresPricingCache` (901 lines + 4 mixins) owns persistence for every domain | `providers/storage/postgres.py:93` |
| P2 | All background work runs in the API process and loop, sharing one 10-connection pool: cache maintenance, alerts, base collection, patrol, notifications, demand refresh, vehicle warmup, egress probe, top-tier refresh | `app/bootstrap.py:121,205,265-326`; runtime.md §2 |
| P3 | Workers depend on `SmartService` (`BaseCollection(smart)`, `InventoryPatrol(smart)`, `DemandQueryRefresh(smart)`); bootstrap sets `smart.base_collection` / `smart.hot_refresh` | `bootstrap.py:179-326` |
| P4 | Progressive jobs are process-local; a poll on another instance returns 404 | `services/pricing/progressive.py:28`, `api/smart.py:44` |
| P5 | `SharedPricingCache._db("name")` `getattr` dispatch used by `base_collection`, `demand_refresh`, `inventory_patrol` and route `api/sources.py:150`; `cache_port.py` declares 8 of the methods actually used | `services/pricing/shared_cache.py:57` |
| P6 | Signing key and alert authorization sit behind the "pricing cache" name; without DB the key is random per process; no key rotation | `pg:350`, `bootstrap.py:291`, `signer.py` |
| P7 | Peer frontend features import each other (decide↔setup, my↔setup, my→decide, parts→my/setup). Top-level composition (`App.tsx`, `ServiceTabs.tsx`) is legitimate and not counted | frontend.md §1 |
| P8 | `SearchService` and `SmartService` duplicate vehicle/fuel resolution and routing; smart search with estimated routes runs `SearchService` twice | `search.py:22-108`, `smart.py:147-326` |
| P9 | `HotQueryRefresh` is dead in production; `DemandQueryRefresh` is stored as `smart.hot_refresh` | `bootstrap.py:320`, `source_gate.py:20` |
| P10 | `quotes` (latest candidate per source/station/grade/payment/condition) is written but never read; serving merges `query_cache` blobs in memory | data.md §1 |
| P11 | No lease fencing; an expired base-job owner can still finish; NULL `reported_at` blocks a newer fetch from updating `quotes` | data.md §1 |
| P12 | No station merge/alias handling; no versioned migrations (schema re-applied each boot, including a data backfill) | data.md §1, §7 |
| P13 | `warm_queries.raw_key` persists search viewport/coordinates in plaintext for 14 days | `providers/storage/warm_queries.py:5`, `services/pricing/discovery.py:78,175` |
| P14 | No request id, structured logs or metrics; only `timings_ms` and collection runs | runtime.md §6 |
| P15 | Payment change is handled by rerank only; the backend warns that only originally collected quotes are available | `smart.py:410` |
| P16 | Frontend: duplicated vehicle/MPG fallback rules, two "active vehicle" notions, backup format v1 not evolvable, unguarded IndexedDB upgrades, frontend-only staleness rule | frontend.md §1 |
| P17 | Every push to `main` deploys to production | `.github/workflows/docker.yml:118` |

Kept as-is: the existing layer rules and their tests; pure ranking; `SourceGate`/`CircuitBreaker`/`RequestBudget`; acquisition context vars; single-transaction ingestion with live-lease guard; idempotent `quote_history`; signed snapshots; local-first identity vault; H3 cells; OpenAPI contract.

## 3. Target architecture

### 3.1 Modules

| Module | Owns | Moves from |
| --- | --- | --- |
| `stations` | Canonical id, crosswalk, inventory, discovery cells, aliases | `domain/pricing/identity.py`, `providers/storage/inventory.py`, `services/pricing/discovery.py`, station half of `source_merge.py` |
| `pricing` | Quote facts, latest candidates, eligibility, comparison, payment, history | `domain/pricing/{comparison,payment,grades,trend_analysis}.py`, history SQL |
| `trips` | Routes, detour, route cache, geocoding | `route_estimates.py`, route parts of `search.py`/`smart.py`, `providers/google/routes.py` |
| `recommendation` | Pure cost, ranking, strategies, explanations | `domain/pricing/{ranking,fuel,top_tier}.py` |
| `vehicles` | Catalog, VIN/plate, fuel spec | `domain|services|providers/vehicles` |
| `parts` | Part identity, cross-reference, fitment evidence | `providers/parts`, `api/parts.py` |
| `alerts` | Installations, watches, policy, dedupe, delivery | `domain|services/pricing/alerts.py`, `providers/notifications` |
| `acquisition` | **What/when/where** to fetch public data: base collection, hotspots, demand refresh, patrol, collection events | `services/pricing/{base_collection,demand_refresh,inventory_patrol,collection_notifications}.py`, `hotspot_coverage.py`, `warm_queries.py`, `collection_events.py` |

`infrastructure/provider_runtime` owns **how** any external call runs (slots, coalescing, breakers, budgets, egress, response cache, telemetry); see runtime.md §1. `HotQueryRefresh` is deleted, not moved.

Workflows (`workflows/smart_search`, `workflows/offline_pack`) compose modules and may hold a unit of work; they own no tables.

### 3.2 Package layout

```text
backend/gaswise/
├── main.py
├── app/             # settings, composition root, runtime roles
├── modules/<name>/
│   ├── public/      # types.py, queries.py, commands.py — the only cross-module surface
│   ├── domain/      # pure; no I/O
│   ├── application/
│   ├── adapters/    # postgres/, providers/, query adapters
│   └── api.py       # router (optional)
├── workflows/
├── contracts/       # HTTP schemas (public OpenAPI unchanged)
├── infrastructure/  # database, migrations, http, provider_runtime, security, observability
└── shared/          # geo, units, clock, errors
```

Small modules MAY omit layers they do not need.

### 3.3 Dependency DAG

| Module | May depend on (public only) |
| --- | --- |
| stations | — |
| vehicles | — |
| trips | — |
| pricing | stations (types, queries) |
| recommendation | pricing, trips, vehicles (**types only**) |
| parts | vehicles (types, queries) |
| alerts | pricing, stations (types, queries) |
| acquisition | stations, pricing (types, commands for ingestion) |
| workflows | any module's public surface |
| app | everything |

Rules (enforced by `tests/app/test_package_boundaries.py`, including function-local imports):

- Cross-module imports go only to `modules.<other>.public.{types,queries,commands}`; nothing else in another module is importable.
- `public/types.py` holds plain data (dataclasses/pydantic) and MUST NOT import `application` or `adapters`. A `domain/` package may import another module's `public.types` only.
- `public/queries.py` and `commands.py` declare protocols; implementations live in `application/` and are wired in `app/`.
- `infrastructure` and `shared` import no module, workflow or app.
- No cycles between modules; the matrix above is the allow-list, changes need a proposal edit.
- HTTP contracts stay in `contracts/`; modules map to/from them in `api.py`.

### 3.4 Data, pricing, cache

Specified in [data.md](data.md): table ownership, unit-of-work boundaries, authorized cross-owner read joins, lease fencing, the `quote_history` → `quotes` → query-time eligibility pipeline, the cache matrix, and migration policy (versioned runner, expand → migrate → contract).

### 3.5 Price correctness invariants (owned by `pricing.domain`)

A quote carries station, grade, payment terms, purchase condition, source, `reported_at` and `fetched_at`. Station existence MUST NOT imply a valid price. Re-fetching an old quote MUST NOT advance `reported_at`. Cash, credit and member prices MUST NOT be compared as one. Freshness is evaluated at query time; unknown, stale or conflicting quotes MUST NOT be presented as valid. History MUST NOT invent dates or values.

### 3.6 Runtime, search lifecycle, privacy, observability

Specified in [runtime.md](runtime.md).

### 3.7 Provider capability ports

`StationDiscoveryPort`, `FuelQuotePort`, `RegionalPricePort`, `RouteProviderPort`, `VehicleCatalogPort`, `PartsCatalogPort`, `FitmentEvidencePort`, each in its owning module's `public`. Adapters implement only what they support. Per-source policies (deadlines, pacing, ramp) remain per source inside provider runtime.

### 3.8 Frontend

Specified in [frontend.md](frontend.md).

## 4. Open decisions

| ID | Decision | Default until decided | Owner |
| --- | --- | --- | --- |
| D1 | `quote_history` retention beyond 90 days | 90 days | Product owner |
| D2 | Public demand privacy | Resolution-7 H3 cells with bounded options | Owner + V2-04b |
| D3 | Station canonical-id change handling | Alias table, resolve on read | V2-03 |
| D4 | Circuit breaker / coalescing across processes | Per process, bounded by DB budget | V2-07 |
| D5 | Progressive search session across instances | Single API instance | Owner before any multi-instance deploy |
| D6 | Signing-key rotation | Key ids, verify current + previous | V2-06 |

## 5. Verification architecture

### 5.1 Benchmarks

| Tier | Setup | Purpose | Status |
| --- | --- | --- | --- |
| Deterministic | Fakes, in-memory store (`scripts/diagnostics/architecture_baseline.py`) | Code paths, call counts | Landed in V2-00 |
| Infrastructure | Real PostgreSQL (compose), fake providers with injected latency/failure | SQL time, pool wait, concurrency, contention | V2-00b |
| Controlled live | Real providers under a small fixed budget, owner-run | Real latency, first-result time | Owner-triggered, before V2-05 and at V2-09 |

Scenarios: cold, warm, partial cache, stale cache, concurrent same area, different areas, rerank, provider timeout/refusal, background contention, frontend slow 3G/offline. SQL is judged by time, rows scanned and pool wait, not only query count. All comparisons use identical radius, candidate count, coverage and freshness.

### 5.2 Acceptance targets (calibrated against V2-00/00b baselines)

| Metric | Target |
| --- | --- |
| Warm search P95 (infra tier) | −30% vs baseline, or non-regression (≤ +5%) if profiling shows no headroom |
| Upstream calls per search at equal coverage | −30%, or non-regression with evidence |
| Rerank P95, backend, fixture of 200 candidates | ≤ 100 ms, zero provider and store calls |
| API P95 under background collection | ≤ +10% vs idle |
| Main-route gzip JS | ≤ baseline; parts/garage lazy |
| Correctness | Goldens unchanged except listed intended fixes |
| Failure | No fabricated price, no budget overrun, bounded waits |
| Local data | v1 backups and current IndexedDB fixtures restore without loss |

### 5.3 Goldens

Goldens pin current behavior. A golden may change only in a commit that names it as an intended fix (e.g. P11 NULL `reported_at`, P15 payment acquisition) and updates the expected file with `GASWISE_UPDATE_GOLDEN=1`.

### 5.4 Extensibility proofs (V2-10)

Judged by the **second** extension's diff:

| Proof | First | Second (the real test) |
| --- | --- | --- |
| Price provider | Fixture provider with a new schema | Second fixture with different ids, payment terms, missing `reported_at`, pagination and partial failure |
| Recommendation | New strategy | Second strategy using different decision inputs |
| Background job | New job | — (must reuse budget, lease fencing, cancellation, telemetry with no runtime edits) |
| Frontend | New feature reusing select-vehicle, select-location, station entity | — (no edits to unrelated features) |

Public contract additions are allowed; edits to unrelated modules are not. No generic plugin registry to satisfy a diff limit.

## 6. Work packages

Standard gate per package: `npm run preflight` and `npm run docs:check`; plus the package's own checks. After each package: fold shipped structure into `docs/architecture/`, update this table and the Handover.

| ID | Package | Depends on | Status |
| --- | --- | --- | --- |
| V2-00 | Audit and deterministic baseline | — | done |
| V2-00b | Observability baseline and infrastructure benchmark | 00 | done |
| V2-01 | Module skeleton, public-surface layout and dependency tests | 00 | done |
| V2-02 | Typed repositories, unit of work, migration runner | 01 | done |
| V2-03 | Stations and pricing pipeline (`quotes` read path behind flag, aliases) | 02, 00b | done (default off) |
| V2-04a | Provider runtime consolidation | 02 | done |
| V2-04b | Acquisition module, lease fencing, decouple from `SmartService` | 04a | done |
| V2-05 | Search workflow, trips, recommendation, recompute rules | 03, 04b | locally verified |
| V2-06 | Vehicles, parts, alerts modules; signing-key rotation | 02 | locally verified |
| V2-07 | Foreground reservation and worker scheduling | 04b, 00b | locally verified, host limits open |
| V2-08 | Frontend layers and state ownership | 00 | locally verified |
| V2-09 | Performance verification | 05, 07, 08 | local measurements complete, tail latency and live checks open |
| V2-10 | Extensibility proofs | 05, 06, 08 | done |
| V2-11 | Legacy removal and doc adoption | all | todo |

**V2-00b** — Request-id middleware, structured JSON request/job log with stage timings and redaction test (runtime.md §6); infra benchmark script against compose PostgreSQL with latency-injecting fakes covering §5.1 scenarios; record numbers in Handover. Done when: logs show stage timings for search and a base job; redaction test passes; infra baseline recorded.

**V2-01** — Create `modules/*/public/`, `workflows/`, `infrastructure/`, `shared/`; encode §3.3 matrix in architecture tests with a shrinking legacy allow-list. No behavior moves. Done when: a deliberate violation (bad module edge, domain importing application, infra importing module) fails the suite.

**V2-02** — Repositories per data.md §2 sharing one pool; `UnitOfWork` for ingestion and job completion; typed ports replace all `_db("…")` calls (P5); `PostgresPricingCache` becomes a delegating facade; migration runner with `schema.sql` as 0001 and the boot backfill moved to a one-off migration. Done when: integration tests pass on PostgreSQL; no `_db(` remains; facade has no SQL.

**V2-03** — Move stations/pricing code; invariant tests (§3.5); fix NULL `reported_at` guard (intended golden change); authorized `stations ⋈ quotes` query adapter; search reads `quotes` behind `GASWISE_QUOTES_READ_MODEL` (default off) with old path kept; alias table (D3) via expand migration; projection rebuild script. Done when: goldens equal with flag on and off; infra warm-search ≤ baseline with flag on.

**V2-04a** — Move `SourceGate`, breakers, budgets, egress and `query_cache` access into `infrastructure/provider_runtime` with an `execute(source, purpose, call)` port; capability ports registered in `app/`. No behavior change. Done when: budget/breaker/egress tests pass unchanged.

**V2-04b** — Acquisition module; workers depend on acquisition ports, not `SmartService` (P3); delete `HotQueryRefresh`, rename internal `hot_refresh` → `demand_refresh` (keep `/v1/sources/refresh-status` path); `lease_generation` fencing (expand migration); investigate D2. Done when: stale-owner-finish test fails before and passes after; no import of smart workflow from acquisition.

**V2-05** — `workflows/smart_search` with runtime.md §4 stages; one vehicle/fuel resolver and route evaluator for both search paths (P8); rerank returns `acquisition_needed` instead of silently reusing (P15, intended change); progressive `cancelled` state and supersede. Done when: goldens equal except listed changes; rerank target met; SSE/progressive events backward compatible.

**V2-06** — Vehicles, parts (fitment judgment in domain, scraping in adapters), alerts (cross-installation access test) modules; signing-key ids and rotation (D6). Done when: module tests pass; old snapshots verify across one rotation.

**V2-07** — Follow the single-process policy in runtime.md §3. Reserve foreground capacity within one pool, bound background work, verify shutdown and test database coordination across a process crash. Measure contention, event-loop lag and memory. Deployment topology stays unchanged.

**V2-08** — frontend.md §2–§5 in small commits (one slice per commit). Done when: frontend.md §7 acceptance passes.

**V2-09** — Profile against 00/00b under identical workload; fix measured bottlenecks only. Done when: §5.2 targets met or justified.

**V2-10** — §5.4. **V2-11** — remove facades, allow-lists, legacy packages and flags; rewrite `docs/architecture/`; delete this proposal.

## 7. Compatibility and rollback

Packages build on each other, so they are **not** independently revertible. Rollback is by compatibility:

| Change type | Rollback |
| --- | --- |
| Pure code move | Revert to the previous commit; facades keep old import paths until V2-11 |
| Module API replacement | Facade or adapter keeps the old contract during transition |
| Schema change | Expand → migrate → contract across separate deploys; the previous image MUST run on the expanded schema; no destructive down migrations |
| New read model | Behind a flag, old path kept until verified in production |
| Background admission | Revert the scheduling change. Pool ownership and schema are unchanged. |
| Browser storage | Versioned upgrade + restore test from old backups; no DB renames |

## 8. Coordination protocol

Any agent (Claude, Codex, Cursor, Antigravity) MAY resume from this file and its siblings.

- One coordinator works the table in dependency order, splits a package into subtasks with **disjoint file scopes**, reviews every diff and commits per package on `main` (owner preference: no feature branches).
- Subtasks MUST NOT commit, push, stash, reset or restore. Large or overlapping subtasks run in their own git worktree and hand back a patch.
- Single-owner files per package (only the coordinator edits): `app/bootstrap.py`, `providers/storage/schema.sql` / migrations, `contracts/openapi.json`, `frontend/src/api/schema.d.ts`, architecture tests, this proposal.
- Never discard another agent's uncommitted work; a cancelled subtask's files are reviewed, not wiped.
- **Pushing `main` deploys to production (P17).** Agents MUST NOT push. The owner pushes after `npm run preflight`.
- Re-run architecture and golden tests before every commit.
- If a session stops mid-package: `git status`, compare with the Handover's subtask list, finish or discard only this package's uncommitted files.

## Handover

- Branch: `main`. Base commit: `5015bfa`. Latest V2 commit: see `git log -- docs/proposals/architecture-v2`.
- Current state: **V2-00 through V2-04b complete, V2-05 through V2-08 locally verified, V2-09 measurements below**. Provider capability ports and runtime are wired.
- V2-00 results:
  - Goldens: `backend/tests/golden/` (16 tests). Regenerate only for an intended change: `GASWISE_UPDATE_GOLDEN=1 uv run pytest tests/golden`. Smart goldens mask timestamps; domain goldens use a fixed clock. No fixture reaches decision `robust`.
  - Baseline: `cd backend && uv run python ../scripts/diagnostics/architecture_baseline.py --runs 50`.

| Metric (deterministic tier, `847d8b8`, 3 stations / 1 ranked) | Value |
| --- | --- |
| Cold search | 4 provider calls, 20 store calls |
| Warm search | 0 provider, 8 store calls; P50 5.1 ms, P95 5.6 ms |
| Rerank | 0 provider, 0 store; P50 0.81 ms, P95 0.94 ms |
| Frontend JS | 34 chunks, 305,620 B gzip; vendor-react 64,857; MyPage 26,024; Decide 24,958 |

- Revision 2 audits (read-only, folded into the specs): data/transactions, runtime/privacy/CI, frontend state.
- Known issues: `ruff check ../scripts` has 35 pre-existing errors; CI lints only `gaswise tests`; AGENTS.md command drifts from CI. Out of V2 scope.
- Open decisions needing the owner: D1 (history retention), D5 (multi-instance API). Others have defaults.
- V2-00b baseline (before repository split). Run `uv run python ../scripts/diagnostics/infrastructure_baseline.py` from backend with `GASWISE_BENCHMARK_DSN` set to loopback compose PostgreSQL with CREATEDB. PG 16.14, 20 batches per scenario, 20 ms synthetic provider delay, 10 km, three stations, concurrency four. Service timings exclude HTTP.
- P95 ms: cold 86.25 (four loads), partial 57.94, stale 21.36, warm 17.71 (zero loads, 11 SQL calls, SQL 11.39 ms, checkout 0.09 ms, 543 tuples per batch). Warm during Maps collection 20.56 (+16.1%, above §5.2 target). Same-area batch 75.08, different areas 185.76. Timeout/refusal 71.46/73.80 with two surviving records. Rerank 200 candidates 39.41 with zero SQL or provider calls.
- Local Chrome, production build, open demo fixture, `frontend_network.py --offline`: slow 3G ready 5.92 s (262,600 B), offline reload 0.90 s, no cached API responses. Production host audit remains owner-run.
- V2-02 verified locally on PostgreSQL 16.14. Replaying the previous image schema after migration succeeds. A separate adoption trial with 10,000 synthetic warm queries took 200 ms (18 backend CPU ticks, ~6.4 MB WAL on tmpfs). Production row counts and physical storage costs remain unknown. The owner must approve the first deployment containing the runner.
- Performance remains open. Two paired runs of the same local workload gave warm P95 17.71 → 21.64 and 17.13 → 22.68 ms. Collection P95 after the split was 22.20 and 18.15 ms. The second pair overlapped local testing. Both retained zero warm provider loads. Repeat under isolated load and profile before claiming non-regression. These are synthetic service timings.
- V2-04a resource review (source inspection): gate TTL/LRU capacities 256/64/16, vehicle cache 128 and geocoder 32. Cache copies isolate consumers. Shared reads still prune twice, cleanup can retain many changed blobs, and seed reads load all cached responses. Measure before changing retention or copy semantics. GasBuddy foreground/background sessions are separate and expire when idle. Browser contexts close per operation or session expiry, Chromium remains resident until shutdown. Runtime memory has not been measured.
- V2-03 local acceptance with the V2-00b workload and `--quotes off`, `on`, `shadow` in separate databases. Warm P95 18.36 → 16.12 ms (baseline 17.71), median SQL calls 10 → 7, zero provider loads. Warm with collection 21.07 → 18.86 ms (+17% vs enabled idle, still above the 10% target). Cold 87.30 → 93.23 ms. Different-area batch 139.34 → 152.91 ms. Rerank 200 P95 31.57 ms enabled with no SQL or provider loads. Small synthetic samples vary. Recheck contention and cold latency before rollout.
- Shadow recorded 145 equal comparisons and 96 timestamp-only differences across 241 comparisons. No station, source, price, terms or ranking differences in this fixture. Both switches remain off by default. Production validation and owner approval for the migration deployment remain outstanding.
- V2-04b chose H3 resolution 7 for public demand. At the synthetic fixture origin the cell expanded from 0.824 to 5.765 km². Sparse coverage stayed at 100% with one call and 11 stations. Dense coverage stayed at 20.963% with 20 calls and 228 → 230 stations. The fixed 85-base plan retains 340 jobs and 2,125 reserved requests. The maximum padded radius increased from 20.6 to 21.6 km.
- V2-04b local 20-batch PostgreSQL benchmark, default quote path: warm P95 18.79 ms with zero provider calls, concurrent collection 20.75 ms (+10.4%, above the 10% target), cold 82.33 ms, rerank 200 candidates 51.39 ms. Production coverage and latency remain unverified. Review the [queue migration](../../architecture/caching/shared-pricing-cache.md#persistent-demand-driven-warming) before owner-approved deployment.
- V2-05 local checks passed with unchanged goldens, 980 backend tests, 242 frontend tests and 16 gateway/analytics tests. The new client handles cancellation and unfamiliar states. Prior installed PWAs were not device-tested. Cancellation and supersession require explicit job IDs. See [smart search](../../specs/pricing/smart-search.md#progressive-jobs).
- V2-05 local PostgreSQL, 20 batches, default quote path. Rerank 200 P95 67.51 ms with zero SQL and provider calls. Warm P95 38.91 ms with zero provider calls, 51.47 ms during collection (+32.3%, above target), cold 123.75 ms. This run excluded concurrent frontend checks. An earlier run overlapping those checks saw warm 199.33 ms and 457.55 ms during collection. No general latency improvement established. The owner-run pre-change live baseline was not collected.
- V2-06 moved vehicle rules and selection, fitment judgment, product and manufacturer parsers, alert policy and delivery, and the vehicle and alert repositories. Local PostgreSQL tests cover installation isolation, legacy v1 snapshots, concurrent rotation, restart and retirement. Smart search and rerank goldens add only `key_id`. No production rotation was performed. See [snapshot signing](../../../infra/README.md#snapshot-signing).
- V2-07 keeps one process and one pool per the working runtime §3. See [foreground capacity](../../architecture/core/service-architecture.md#foreground-capacity). A disposable PostgreSQL process test covers shared budget enforcement, exclusive claims, child termination and fenced recovery. No split deployment was enabled.
- For repeatable contention checks, add `--contention-only --runs 60` to the V2-00b command, then repeat with `--overlap`. Warm and busy measurements alternate order within adjacent pairs. The second run starts each busy search during a simulated Maps response delay. The collector must complete every batch.
- Local 60-pair P95 results in ms. Simultaneous start 24.10 idle → 25.31 busy (+5.0%), collector 86.00. Already fetching 20.08 → 21.39 (+6.5%), collector 57.20. Both had zero foreground provider calls. Peak warm checkouts were two foreground and one background. Four concurrent different-area searches can use all ten. Keep the pool maximum at ten.
- Busy loop lag P95 at a 5 ms sampling interval was 0.83 and 0.46 ms respectively. Benchmark process peak RSS was 99.86 and 100.03 MiB. These are synthetic service measurements without a browser or HTTP server. §5.2 specifies no numerical memory or loop-lag thresholds. Production memory, tail latency and the absolute warm target vs 17.71 ms remain open for V2-09.
- V2-08a started with IndexedDB upgrades and v1 backup validation. Garage fallback, keyed identities, mileage basis, stale-response sequencing and backend freshness labels are in place. The production graph now enforces downward imports and public slice entry points. A temporary negative fixture rejected a peer type import, an upward dynamic import and a private re-export. Search tests cover cancelled jobs and price-only reacquisition.
- V2-08 local verification included 248 frontend tests, 16 gateway tests, 34 backend golden/boundary tests, architecture, typecheck, lint (three existing effect warnings) and a production build. Headless Chrome with demo search and an empty garage displayed Fuel, Parts and My at 375 and 1280 px without horizontal overflow. No live services or physical devices were used.
- Node gzip of route entry JS measured Decide 22,953 B and My 20,995 B, below 24,958 and 26,024 B respectively. These exclude shared and deferred dependencies. All JS combined measured 313,995 B vs 305,620 B (+2.7%). V2-10 retains the feature extension proof.

### V2-09 local performance verification

2026-12-15, Python 3.14.10, loopback PostgreSQL 16.14 on tmpfs, quote projection off. Used the V2-00/00b commands above with synthetic providers. Replayed `1d766c2` from an archive and measured `4582524` before optimizing. Service measurements exclude HTTP. The three post-change runs each use 20 batches per scenario. Values are individual P95s in ms, not pooled percentiles.

| Scenario | 00b replay | Before grid change | After 1 | After 2 | After 3 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Cold | 81.83 | 92.40 | 85.66 | 63.83 | 63.03 |
| Partial | 54.07 | 59.40 | 43.29 | 41.77 | 37.96 |
| Stale | 19.88 | 22.47 | 15.48 | 13.22 | 12.18 |
| Warm | 17.54 | 23.34 | 18.35 | 11.93 | 33.88 |
| Warm with collection | 22.86 | 23.23 | 15.48 | 11.71 | 34.97 |
| Same area ×4 | 79.10 | 78.48 | 65.19 | 60.91 | 61.85 |
| Different areas ×4 | 156.44 | 179.87 | 143.29 | 158.85 | 146.88 |
| Timeout | 78.10 | 77.28 | 66.11 | 72.16 | 59.36 |
| Refusal | 78.35 | 106.24 | 75.78 | 72.91 | 60.24 |
| Rerank 200 | 36.12 | 33.85 | 50.47 | 33.26 | 53.39 |

- Profiling 50 deterministic iterations identified redundant H3 work during concurrent cache reads. Lazy grid construction reduced distance calls from 106,116 to 3,606. Warm P95 fell from 5.53 to 3.66 ms. In a separate 60-pair alternating PostgreSQL comparison, only the Coverage implementation changed on one warmed service. P50 fell from 14.08 to 10.20 ms and P95 from 21.91 to 14.94 ms (−31.8%). Station IDs and prices matched every pair. Both used 10 SQL calls, 22 tuples per batch and zero provider calls.
- Absolute warm P95 remains inconsistent against 17.71 ms. The third full run exceeded even the +5% fallback. SQL P95 ranged from 6.36 to 19.40 ms, checkout P95 from 0.14 to 0.22 ms and reads from 490 to 503 tuples per warm batch vs 543 on replay. Timed SQL includes event-loop scheduling. No evidence supports increasing pool capacity.
- All simultaneous-start full runs stayed below +10% collection overhead. With 60 alternating pairs, 12.39 → 12.33 ms at simultaneous start. Three active-fetch runs (`--overlap`) showed +23.2%, +3.1%, +14.0%. Three additional instrumented runs showed +1.6%, −41.8%, +11.3%. In 170/180 instrumented samples the search finished before the simulated response arrived. This rules out that response's database writes for those samples only. Every collector completed. Repeat on a dedicated host before accepting the warm and contention gates.
- Three stations, four cold loads and zero warm loads matched baseline. Different-area loads dropped from 16 to 13 per batch. Timeout and refusal retained two records without quotes from the failed source. Rerank stayed below 100 ms with zero SQL or provider calls. Goldens unchanged.
- Headless Chrome slow 3G with the open demo, one paired run per mode. With service workers blocked (`frontend_network.py --repeat`), first pick 5.98 → 6.15 s, bytes at pick 262,604 → 249,387, after one second 262,604 → 259,698. Online reload 0.63 → 0.61 s and 14,364 → 14,487 B. Separate `--offline` run reloaded in 0.86 → 0.87 s. No hidden tab downloads or API shell entries. Entry gzip met the V2-08 gate. Smaller first transfers did not improve first-pick time.
- Production host resource audit (2026-12-21T21:42Z, `72d665c`, read-only): host load `0.64 / 0.78 / 0.77`, `1905` MiB RAM (`369` MiB available), `gaswise-backend` `50.94 MiB / 384 MiB` (`0.14%` CPU, `0` restarts), `gaswise-frontend` `32.3 MiB / 128 MiB` (`0.00%` CPU, `0` restarts), `postgres` `115.2 MiB / 512 MiB` (`gaswise` DB: `4` connections, `1,549,163,543` bytes). Controlled live search comparison remains open.
- V2-10 extensibility proofs added and verified with zero edits to unrelated modules or runtime files:
  - Backend: `backend/tests/app/test_v2_extensibility_proofs.py` proves a second `PriceSource` fixture (custom schema, different IDs, payment terms, missing `price_updated_at`, pagination, and partial page failure) via `SourceRegistry`, a second recommendation strategy using different decision inputs via `recommendation.public.queries`, and a new background job reusing `SourceGate`, `acquisition`, lease fencing, cancellation, and `@job` telemetry.
  - Frontend: `frontend/src/test/v2Extensibility.test.ts` proves a new widget/page slice composes `features/select-vehicle/index.ts`, `features/select-location/index.ts`, and `entities/station/index.ts` cleanly under `frontend/architecture.mjs`.
