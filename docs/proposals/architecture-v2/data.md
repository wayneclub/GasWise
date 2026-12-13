# Architecture V2 — Data ownership, transactions, pricing and cache

> Status: active work. Last updated: 2026-12-13.

Part of [Architecture V2](README.md). Evidence is relative to `backend/gaswise/providers/storage/` at commit `ac890c8` (`pg` = `postgres.py`, `ce` = `collection_events.py`, `inv` = `inventory.py`, `hs` = `hotspot_coverage.py`, `wq` = `warm_queries.py`).

## 1. Verified current state

- 20 tables in one schema file, no views. Schema is applied on **every startup** inside one transaction under `pg_advisory_xact_lock` (`pg:109`); changes are appended `IF NOT EXISTS` / `ADD COLUMN IF NOT EXISTS`. There is no versioned migration runner. `schema.sql:283-286` re-runs an unconditional `UPDATE warm_queries SET request_cost=…` backfill on each boot.
- No network call runs inside a storage transaction (`pg:221`, `pg:593`, `ce:61`).
- Ingestion is already one unit of work: `save` (`pg:624`) updates `query_cache` under a live-lease guard, then in the same transaction `_remember_inventory` and `_observe` write `stations` → `quotes` → `quote_history` → `quote_daily` (`pg:676-708`).
- Re-sent batches are idempotent: `quote_history` is keyed by `sha256(source, station, fuel, payment, condition, price, reported_at|fetch date)`; conflicts only widen `first_seen/last_seen`.
- `quotes` already is a latest-quote-candidate table keyed by `(source, station_id, fuel_type, payment_type, purchase_condition)` with `reported_at`, `fetched_at`, `expires_at` and an out-of-order guard (`pg:683-685`). **Nothing reads it.** Serving reads `query_cache` response blobs and merges in memory (`services/pricing/source_merge.py`); alerts derive "current" by a LATERAL over `quote_history` (`pg:408-445`).
- Out-of-order guard gap: when the incoming `reported_at` is NULL, `EXCLUDED.reported_at >= quotes.reported_at` is NULL, so an unexpired row is never updated by a newer fetch without a report time.
- Canonical station ids come from providers (`google_places:<id>`, fallback `gasbuddy:<id>`); `stations` is unique only on `(source, station_id)`; `canonical_id` is intentionally non-unique (it is the grouping key). There is no merge/alias table: if a canonical id changes, history keeps the old id and alert watches update only when re-saved.
- Leases are owner-string only; no generation/fencing token. Response cache `save`/`renew` also check `lease_until > now()`. Base-job finish (`ce:65,108`) checks owner only, so an expired owner can still finish if nobody re-claimed.
- Retention: `quote_history` and `quote_daily` are deleted after 90 days of `last_seen_at` (`pg:879-880`). `cleanup` is several separate statements, not one transaction.

## 2. Table ownership

| Table | Owner module | Writers (current) | Cross-module readers allowed |
| --- | --- | --- | --- |
| `stations`, `discovery_cells` | stations | `_upsert_stations`, `seed_station_inventory`, `_remember_inventory` | pricing, acquisition (query adapter joins) |
| `quotes`, `quote_history`, `quote_daily` | pricing | `_observe` | alerts, acquisition reporting (read only) |
| `query_cache`, `source_limits` | provider runtime | `claim/fail/renew/release/save`, `consume/cooldown`, ramp | acquisition (status) |
| `warm_queries`, `base_collection_jobs`, `collection_runs`, `collection_notifications`, `collection_notification_clock`, `discovery_patrol` | acquisition | wq, base job, ce, inv patrol methods | operations API (read) |
| `vehicle_records` | vehicles | `write_vehicle` | — |
| `alert_installations`, `alert_watches`, `alert_need_state`, `alert_outbox`, `alert_inbox` | alerts | alert methods | — |
| `runtime_secrets` | security (infrastructure) | `snapshot_signing_key` | — |

Rules:

- Only the owner's repository writes its tables. A **workflow-level unit of work** MAY span several owners' repositories in one transaction (ingestion does today); the repositories still issue their own SQL.
- Cross-owner **reads** MAY be done by a named query adapter that joins tables (e.g. `stations` ⋈ `quotes` for nearby latest prices). Each such adapter is listed in its owning module and covered by a test; do not turn one join into N service calls.
- Tables are not moved to separate PostgreSQL schemas in V2.

## 3. Transaction boundaries

| Operation | Boundary | Required properties |
| --- | --- | --- |
| Provider fetch | Outside any transaction | Budget consumed before; lease held on `query_cache` |
| Ingestion (`save` → inventory → stations → quotes → history → daily) | One transaction, as today | Live-lease guard first; idempotent on re-send; newer-only update of `quotes` |
| Direct `observe` (smart enrich) | One transaction | Same as ingestion minus cache row |
| Job completion (`finish_base_job`) | One transaction with `source_limits` + `collection_runs` | MUST reject an expired lease (add `lease_until > now()` or a generation check) |
| Alert candidate claim/finish | One transaction each | Dedupe on `watch:id:observation_key` (exists) |
| Station canonical change | Not supported today | Decision D3 below |
| Cleanup | Per statement | Acceptable (each delete is independent); document, do not wrap |

Lease fencing (V2-04): add a monotonically increasing `lease_generation` to `base_collection_jobs`, `warm_queries`, `discovery_patrol`; claims increment it, finishes match it. `query_cache` keeps its owner + `lease_until` check.

## 4. Pricing pipeline

```text
Provider quote ──► quote_history (facts, idempotent)  ──► price history, payment inference, alerts
              └─► quotes (latest candidate per source/station/grade/payment/condition)
                        │
                 query-time eligibility (pricing.domain: freshness at *now*, conflicts, payment, octane)
                        ▼
                 comparable quotes ──► recommendation, leaderboards, alerts
```

- `quotes` is the latest-candidate read model. V2-03 makes search read it (joined with `stations` by an authorized query adapter) **behind a flag**, keeping the `query_cache` blob path as the default until golden and baseline checks match; then the blob path is retired.
- Validity is never stored as a boolean: `expires_at` is advisory; eligibility and freshness are computed at query time from `reported_at`, `fetched_at` and source policy, so a quote can go stale with no write.
- Time fields keep current names: `reported_at` (source report = contract `price_updated_at`), `fetched_at` (GasWise fetch), `first_seen_at`/`last_seen_at` (history), `expires_at` (policy). No `ingested_at` is added unless a need appears.
- Fix the NULL `reported_at` guard: a newer `fetched_at` with NULL `reported_at` MAY refresh `fetched_at` but MUST NOT replace a non-null `reported_at` or price.
- Projections (`quotes`, daily/regional stats) are rebuildable from `quote_history` within the retention window; a rebuild script ships with V2-03.

Retention decision **D1** (owner to confirm): keep `quote_history` at 90 days (current behavior, minimal storage, history UI limited to 90 days) or extend. The proposal does not change it.

## 5. Cache specification

| Cache | Owner | Scope | Key | Freshness / expiry | Cross-process | Failure behavior | Privacy |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Provider response (`query_cache`) | provider runtime | Shared, cross-user | `sha256("pricing-v1:" + raw_key)` | `fresh_until`, `stale_until`; serve stale while one owner refreshes | DB lease | Failure cooldown columns; stale served with warning | Key hashed; payload public data only |
| In-process gate cache (`SourceGate` TTLCache) | provider runtime | Per process | sha256 of request | Source TTL | No | Failure cache per process | Same |
| In-flight coalescing | provider runtime | Per process | Request key | Duration of call | No (V2-07 decision D4) | Waiters share failure | — |
| Station inventory | stations | Shared | `(source, station_id)`, `canonical_id` | Never expires; `seen_at` | DB | — | Public |
| Geographic coverage (`discovery_cells`, hotspots) | acquisition | Shared | `(source, cell_id, radius)` | 90 days | DB | — | Public |
| Latest quotes (`quotes`) | pricing | Shared | source/station/grade/payment/condition | Query-time eligibility | DB | Missing → acquisition need | Public |
| Demand queue (`warm_queries`) | acquisition | Shared | hashed key + `raw_key` | 14 days | DB lease | — | **Stores provider request JSON incl. search coordinates in plaintext** (decision D2) |
| Route results | trips | Per process, gate TTL | Route request | Gate TTL | No | Estimated routes fallback | Private; MUST NOT enter shared tables |
| Search snapshot | client | Per user, client-held | — | `expires_at`, HMAC signed | Signing key in DB | 409 on bad signature | Contains origin/destination/vehicle in plaintext on the client; never stored server-side |
| Geocoding | trips | Per process dict | Query string | Process lifetime | No | — | Private input; keep process-local |

Coverage ≠ freshness: a covered cell says the station set was discovered recently; price freshness is per quote. Acquisition decides refetch from both, separately.

## 6. Decisions

| ID | Decision | Default until decided |
| --- | --- | --- |
| D1 | `quote_history` retention beyond 90 days | Keep 90 days |
| D2 | `warm_queries.raw_key` holds search viewport/coordinates for 14 days. Coarsen to H3 cell / tile before persisting, or accept as public tile data | Investigate in V2-04; coarsening must keep refresh coverage equal |
| D3 | Station canonical-id change: add `station_aliases(old_canonical_id → canonical_id)` and resolve on read, vs. rewrite history | Resolve on read via alias table, no history rewrite |

## 7. Migration policy

- Introduce a versioned migration runner (ordered files, applied-version table, still under the advisory lock) in V2-02 before any further schema change; current `schema.sql` becomes migration 0001. Move the boot-time `warm_queries` backfill into a one-off migration.
- Every schema change follows expand → migrate → contract across separate deploys; contract only after the new path has run in production.
- No destructive down migrations; rollback = redeploy the previous image, which must tolerate the expanded schema.
