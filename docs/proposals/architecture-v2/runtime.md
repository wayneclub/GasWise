# Architecture V2 — Runtime, search lifecycle, privacy and observability

> Status: active work. Last updated: 2026-12-13.

Part of [Architecture V2](README.md). Evidence is relative to `backend/gaswise/` at commit `ac890c8`.

## 1. Acquisition vs provider runtime

| Layer | Decides | Owns (current code) |
| --- | --- | --- |
| `modules/acquisition` | **What / when / where** to fetch public data | Base collection, hotspots, demand refresh (`demand_refresh.py`), inventory patrol, collection events/notifications, acquisition job leases |
| `infrastructure/provider_runtime` | **How** any external call executes safely | `SourceGate` slots and coalescing, `CircuitBreaker`, `RequestBudget` + `source_limits`, egress pool and quarantine, timeouts/backoff, acquisition context vars, provider response cache (`query_cache`), telemetry hooks |
| `modules/*/adapters/providers` | Protocol translation | GasBuddy, Google, Waze, AAA, vehicles, parts |

Provider runtime is generic: parts, VIN and routing calls use it without depending on acquisition. Acquisition calls adapters **through** the runtime. Runtime imports no module; modules depend on runtime ports (`execute(source, purpose, call)`), wired in `app/`.

## 2. Process-local state (verified)

| State | Location | Coordination | Effect of a second process |
| --- | --- | --- | --- |
| Source slots (gasbuddy 1, maps 8, waze 2, aaa 1, routes 8) | `services/pricing/source_gate.py:29-34` | Local | Concurrency per provider multiplies; DB budget still caps counts |
| In-flight coalescing | `source_gate.py:22-23` | Local | Duplicate upstream calls |
| Gate TTL / failure caches | `source_gate.py:35-60` | Local | Duplicate cache, divergent failure memory |
| Circuit breakers | `circuit_breaker.py` | Local | One process open, another still calling |
| Request budget | `providers/storage/request_budget.py` → `source_limits` | **DB global** | Correct |
| Response cache lease | `query_cache` | **DB** | Correct |
| Warm query / base job / patrol / alert leases | DB | Owner string, no fencing | See data.md §3 |
| Egress quarantine and latency | `providers/http/egress_pool.py:107-136` | Health file shared, quarantine local | Divergent quarantine |
| GasBuddy sessions | `providers/gasbuddy/*session*.py` | Local | More sessions and challenge risk |
| Google session renewal | `providers/google/session_renewal.py:48` | File `flock` | Same host/volume only |
| Progressive jobs | `services/pricing/progressive.py:28` | Local | Poll on another instance → 404 |
| Top-tier refresh, geocoding cache | `top_tier.py`, `providers/geocoding.py:49` | Local | Duplicate refresh |
| Signing key | `runtime_secrets` | DB; random per process without DB | Signatures fail across instances without DB |
| DB pool | `pg:98` min 2 / max 10, one pool for API and all workers | — | API and background compete for 10 connections |

## 3. Runtime roles and resource policy

`GASWISE_ROLE=all|api|worker`, default `all` (current behavior).

| Role | Starts | DB pool | Provider slots |
| --- | --- | --- | --- |
| `api` | HTTP, progressive jobs, foreground acquisition | Own pool, foreground size | Foreground slots |
| `worker` | Base collection, patrol, demand refresh, alerts, collection notifications, top-tier refresh, GasBuddy browser session, Google session renewal | Own pool, background size | Background slots |
| `all` | Both, in one process | Split pools by purpose even in `all` | Both |

Preconditions before running `api` and `worker` as separate processes in production:

1. Budget, leases and response cache remain DB-coordinated (already true); add lease generation fencing (data.md §3).
2. Exactly one process owns provider session renewal and browser workers (the `worker`); `api` reads session files only.
3. Circuit breaker state: accept per-process breakers (each still bounded by the DB budget) **or** persist open/cooldown in `source_limits` (decision D4).
4. Cross-process tests: concurrent API + worker do not exceed budget; two workers never run the same job concurrently; a killed worker's job is re-claimed after lease expiry; a stale worker cannot finish a re-claimed job; background load raises API P95 ≤ 10%.

Multi-instance `api` is **out of scope** until decision D5 (progressive sessions) is made.

## 4. Search lifecycle

Stages and their outputs:

| Stage | Input | Output | Valid while |
| --- | --- | --- | --- |
| Context | origin, destination, vehicle, fuel, radius, prefs | `SearchContext` | Inputs unchanged |
| Candidates | context | stations + latest quotes from DB | Coverage and quote freshness OK |
| Coverage check | candidates | `AcquisitionNeed` per source/cell | — |
| Acquisition | need, budget | new quotes ingested | Budget available; source healthy |
| Routes | context, shortlist | route estimates | Origin/destination unchanged; route TTL |
| Recommendation | quotes, routes, vehicle, rank options | ranking, strategies, explanations | Pure; recomputed on any rank option |
| Delivery | all | result + signed snapshot + quality/coverage | `expires_at` |

Change → recomputation:

| Change | Recompute | May need acquisition? |
| --- | --- | --- |
| Sort / strategy / time value / cashback | Recommendation | No |
| Payment method | Eligibility + recommendation | **Yes**, if no quotes for the new payment exist; today the backend only warns ("only originally collected quotes are available", `smart.py:410`) |
| Vehicle | Fuel/grade, MPG, eligibility, recommendation | Yes if grade changes |
| Destination | Routes, coverage | Yes |
| Radius | Candidates, coverage | Yes |
| Time passes / stale quotes | Eligibility | Yes if stale |

`rerank` stays pure (no provider calls). When rerank cannot satisfy the change it returns a structured `acquisition_needed` reason and the client starts a scoped search; rerank never fetches.

Progressive states today: `pending → partial → complete | failed`, TTL 300 s, max 8 active / 100 total, no cancel, no server-side supersede. Target: add `cancelled` and an explicit cancel on supersede (client sends the previous job id); stale-response protection on the client via request sequence (frontend.md §3).

## 5. Privacy

| Data | Server may process | Server may persist |
| --- | --- | --- |
| Origin / destination / route | Yes, per request | Only inside the client-held snapshot and process-local progressive job (≤ 300 s) |
| VIN / plate | Yes, per request | Never (vehicle catalog stores public model data only) |
| Search viewport / tile for public price acquisition | Yes | As public acquisition demand — see data.md D2 |
| Push subscription | Yes | Encrypted (`alert_installations`) |

Progressive search (decision **D5**): a progressive job holds a `SmartResult` with query and vehicle profile, so it is a **private search session**, not an acquisition job. It MUST NOT move into the shared job tables. Options:

| Option | Scale-out | Restart recovery | Privacy cost |
| --- | --- | --- | --- |
| Single API instance, in-memory (current) | No | Lost (client re-searches) | None |
| Sticky routing | Yes, per session | Lost on instance death | None |
| Client-held snapshot + rebuild | Yes | Client re-polls by rebuilding from snapshot | None new |
| Short-lived private session table (encrypted, TTL ≤ 5 min) | Yes | Yes | New server-side storage of trip data |

Default: keep single API instance; evaluate client-held rebuild in V2-07. Public acquisition needs discovered during a search are written as acquisition demand (no user data), which is already how `warm_queries` works.

Signing key (decision **D6**): production MUST have PostgreSQL (or a provided secret) for the key; without it the process uses a random key and logs a warning (dev only). Rotation: introduce key ids (`snapshot-signing-v2`), sign with the newest, verify against current + previous until the longest snapshot `expires_at` passes.

## 6. Observability

Today: uvicorn default logging, no request id, no metrics endpoint, `timings_ms` on smart results, collection telemetry in `collection_runs`.

Target (starts in V2-00b, not at the end):

- Request id middleware (accept/emit `X-Request-ID`), contextvar propagated into acquisition context and job logs.
- Structured JSON log line per request and per job with stage timings (context, candidates, provider wait, routes, ranking, serialization), cache hit/miss/stale counts, upstream call counts, DB time and pool wait.
- Redaction rule: logs and telemetry MUST NOT contain coordinates finer than an H3 cell, VIN, plate, tokens or push endpoints; a test asserts redaction.
- No Prometheus/OpenTelemetry stack in V2; a JSON log is enough to compare before/after.

## 7. Deployment

Verified: `.github/workflows/docker.yml` deploys to the `production` environment on **every push to `main`** after tests (`if: github.ref == 'refs/heads/main'`), via `infra/actions-deploy.sh` → `infra/deploy.sh` with image rollback on failure; no DB migration step. Therefore:

- Pushing `main` = production deploy. Agents MUST NOT push; the owner pushes after `npm run preflight`.
- Each V2 commit on `main` must be deployable on its own (flags default to current behavior).
- Role split and schema changes need an explicit owner go-ahead before the push that ships them.
