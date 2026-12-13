# Weak-network performance audit — 2026-12-08

> Status: current. Last updated: 2026-12-13.

The working tree now reduces initial transfers, suppresses duplicate search snapshots and supports an offline reload of the previously loaded fuel page. This release also includes named-station comparisons and station/brand preferences.

## Findings and changes

1. **Polling amplified both traffic and failures.** The browser polled every 500 ms, while the backend ignored `after_revision` and returned the entire signed snapshot even without a new result. The gateway permits 30 API requests per minute per connection address, so a long-running search could consume its allowance through polling alone. The backend now waits up to 15 seconds for a change and omits unchanged in-progress results; the client backs off between unchanged polls and keeps usable partial results if a later poll fails. Completed responses still include the snapshot for compatibility with existing clients.
2. **Hidden tabs were still mounted.** React `lazy()` did not defer the Parts and MyPage downloads because both components rendered inside `hidden` containers. They now mount on the first explicit visit and retain their state afterward. A slow source no longer disables station search once the first usable snapshot has arrived.
3. **Signed snapshot uploads and origin responses lacked compression.** The gateway now compresses eligible text/JSON responses with gzip, including the HTML, JavaScript and API payloads. The client compresses JSON uploads at 32 KiB or larger only after the gateway advertises support and only when browser `CompressionStream` is available. Older gateways and the development proxy retain plain JSON. Decompressed request size remains capped at 1 MiB; malformed/compression-bomb requests are rejected. Compressed immutable assets have a bounded memory cache.
4. **No offline app shell existed.** The service worker previously handled push notifications only. It now caches public same-origin app assets and warms resources that finished before worker activation. Warmed HTML is promoted only when its bootstrap is cached, avoiding a broken offline shell during a deployment. Cached navigation falls back after a 1.5-second network budget, or immediately when offline. No API responses, signed snapshots, profiles or vehicle images enter this cache. Existing price recovery remains in per-tab session storage with its existing 30-minute retention and original source timestamps; an offline banner identifies data that has not been refreshed.
5. **Slow-network work did not adapt.** Optional wider-price acquisition and route enrichment are now left to explicit user actions on constrained or data-saving connections. Passive refresh is approximately five minutes instead of two, and GPS-triggered acquisition has a 30-second normal / 120-second constrained cooldown in addition to the 400 m threshold. Browser network hints are optional; browsers without them retain normal behavior.
6. **Network failures could destroy the UI.** Each API request now has a 65-second deadline covering body transfer as well as response headers. Lazy panels have loading and failure states, so a failed chunk download does not unmount other loaded panels. Existing comparisons survive background failures.

## Measurements

Local production build, disposable headless Chrome, synthetic demo/fixture prices, GPS at a fixed LA location, empty browser cache. Download 750 kbps, upload 250 kbps, latency 400 ms. Service workers were blocked for the comparable cold-load runs. Bytes include completed response headers and bodies through one second after the recommendation appears, rather than total eventual session traffic. These are controlled samples, not production latency percentiles or a measurement of live provider latency.

| Metric | Before | After |
| --- | ---: | ---: |
| First usable recommendation | 12.22 s | 4.93 s |
| Transferred bytes in cold-load measurement | 954,815 B | 259,018 B |
| Requests in measurement window | 30 | 25 |
| Unvisited Parts / MyPage chunks | 2 | 0 |
| Unchanged in-progress poll, four-station synthetic result | 55,821 B | 117 B |

The comparable local cold-load run is about 60% faster and transfers about 73% fewer bytes. A separate offline check verified that a same-tab reload restored the recommendation in 0.48 s, showed the offline banner and cached zero API responses. New prices, previously unvisited panels and fresh route traffic still require a connection.

A read-only check of the live homepage confirmed **Cloudflare already serves Brotli-compressed HTML** (about 13 KB in that response). Therefore the absence of origin gzip must not be described as proof that production sends all assets uncompressed. The local before/after includes adding origin compression; production improvement must be measured after deployment. The duplicate-polling, eager hidden-panel and offline-recovery changes address additional application behavior independently of edge compression.

## Reproduce and verify

From `frontend/`:

```sh
npm test
npm run build
npm run test:gateway
npm run lint
npm run typecheck
```

From `backend/`:

```sh
uv run pytest tests/pricing tests/providers/google/test_maps_web.py -q
uv run python ../scripts/diagnostics/frontend_network.py --url http://127.0.0.1:4173 --max-ready-seconds 8 --output ../artifacts/performance/cold.json
uv run python ../scripts/diagnostics/frontend_network.py --url http://127.0.0.1:4173 --offline --output ../artifacts/performance/offline.json
```

The browser probe requires installed Chrome and a local production gateway backed by demo/fixture data for repeatable timing. It uses synthetic preferences/location and records sizes and paths, never credentials or response bodies. `artifacts/` outputs remain untracked.

Validation: 888 backend tests passed (4 skipped), 234 frontend tests and 15 gateway tests passed. Production build, TypeScript and architecture checks passed. Frontend lint has three existing warnings; the wider backend Ruff audit has pre-existing style issues, while new backend modules pass. Chrome verified offline pack download, new-tab disconnected search for West Covina Costco, and pack removal.


## Release and rollback

No database migration is required. Deploy backend and gateway support before the browser build; older clients retain final search results, and upload compression is negotiated rather than assumed. Roll back backend/frontend builds together if a release fails. The public shell cache is named `gaswise-shell-v1`; clear it during manual local troubleshooting when testing a deliberately older incompatible build. Collection cadence and source budgets are unchanged. Deployment evidence is recorded after rollout.

## Backend ownership and offline limits

The backend calculates eligibility, trip costs and comparison orders. Signed snapshots produce public offline packs with at most 250 records and a prefix index. The browser stores a pack for 24 hours, intersects postings and preserves backend order. Uncached stations/areas, new trip settings and fresh prices require a connection. Original price timestamps remain visible. No signed snapshot, visitor origin/destination or credentials enter the offline pack.

Replacing quadratic coverage quote scans with a first-index map reduced the synthetic 1,000-station CPU median from 114.38 ms to 35.17 ms. This is not end-to-end provider latency.

Before rollout both production containers were healthy, zero restarts, low CPU/memory (backend about 30 MiB, frontend about 5 MiB). The backend received 14.7 GB since November 28; that cumulative counter includes database/internal traffic and cannot establish external bandwidth alone. Collection remains independent of page loads.

Both services build/start independently through generated HTTP contracts. Frontend config no longer reads backend environment files. CI checks all frontend imports including types for cycles, backend package cycles, cross-service source imports and generated contract drift.
