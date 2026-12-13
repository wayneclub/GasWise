# Price cache, freshness and discovery

> Status: current. Last updated: 2026-12-13.

Implemented 2026-10-12. Research reference: [RFC 5861](https://www.rfc-editor.org/rfc/rfc5861), particularly visible stale content, bounded revalidation, and avoiding amplification. GasWise keeps the current screen while a new request runs; it does not silently extend expired source prices after an error.

- Smart acquisition caches each provider query in bounded process memory for 90 seconds. Source ID, exact location, radius, fuel, detail budget and search text participate in the key. Keys are hashed; no disk history or persistent location store. Maps discovery uses stable shared viewport cells with 10% extra radius; results are filtered against the user’s exact original radius. Route endpoints remain exact. Cache entries are deep-copied so tagging, merging or ranking cannot contaminate another search.
- Identical in-flight reads are coalesced. Shared reads survive cancellation by one of several callers. Provider errors have a 30-second cooldown, remain explicitly unavailable, and are never cached as successful price data. Manual refresh bypasses per-query failure cooldown, but a provider-wide rate-limit cooldown still protects queued requests. Successful source results can be reused while another source is unavailable, with the unavailable status shown separately.
- Routes use their own exact origin/destination/via key and expire after 300 seconds. Payment and gallons do not alter a route. Both payment bases are considered during route acquisition, and all originally collected payment variants remain in the signed snapshot.
- Manual refresh bypasses price reuse. Cash/card/gallons/rewards changes call rerank with zero price/route upstream calls. Automatic refresh happens every 120 seconds only while the fuel view is mounted, visible and online. Hidden tabs pause; returning after the interval triggers an update. Errors retain the displayed snapshot with an explicit error and back off to 240, 480, then at most 600 seconds.
- Cache reuse never rewrites `price_updated_at` or `fetched_at`. Ranking recomputes quote age at request time, excludes selected quotes older than 24 hours, preserves unknown timestamp/payment labels and original raw prices, and never treats a cache hit as a new source report. Retrieval, quote age, source and estimated credit adjustment are distinct.
- Results expose `cache_hits`; upstream counters omit hits. `gasbuddy_pages` records actual GraphQL page reads, separate from the high-level source-search count. For multi-worker persistence, lease coordination, and adaptive daily allowance, see [shared pricing cache](shared-pricing-cache.md).

## Bounded pagination & closure precedence

Default source requests remain one GasBuddy page / zero targeted lookups for API compatibility. The frontend first requests one GasBuddy page to reduce cold-search latency and at most five targeted address lookups for unmatched, dated, usable quotes, prioritizing known nearby ZIPs. Once that result is visible, a non-blocking search restores the prior three-page Regular or five-page non-Regular coverage and replaces the snapshot only on success. Batch collection independently keeps its eight-page limit. All requests remain bounded, and provider failures leave the one-page result visible.

When a GasBuddy station matches a permanently closed Google Maps place (observed field `23 = 1`, even when hours field `203` is absent), the closure excludes it from navigation and recommendations under `exclude_closed` / `require_open`, while keeping it discoverable under **Not recommended** with both payment prices and conflicting closure evidence. Unmapped quotes remain visible there without invented coordinates.

## Waze grade reuse and failed Maps waves (2026-10-25)

Smart acquisition now caches Waze's full set of reported grades under
`waze:all-fuels-v1:` with a canonical Regular query descriptor, then selects the
requested grade after reading the cache. Concurrent Regular/Premium requests for
the same viewport coalesce into one acquisition. Fixed-base sampling uses the
same key when its viewport and query limits match; differing radii remain
separate. Demand warming understands this versioned namespace and reloads all
grades after a restart. Existing single-grade keys retain their old behavior
until expiration. Reuse preserves original observation timestamps and does not
infer payment terms or pump octane.

Maps discovery stops expanding when an entire wave fails. Previously, session,
transport or egress failures could expand into all twenty tile attempts. The
first-failed-wave fixture now invokes the provider once instead of twenty times;
an unavailable exit can fail before HTTP, so these are provider invocations,
not necessarily outgoing requests. Earlier successful results and measured
coverage remain available when a later wave fails. This trades opportunistic
recovery on another tile for bounded failure latency and source load; a later
search or background refresh can recover subject to existing cooldowns.
