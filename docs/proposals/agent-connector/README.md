# GasWise Agent Connector

> Status: active work. Last updated: 2026-12-21.

## Decision

Expose a read-only MCP adapter to GasWise. Agent hosts parse natural language and
summarize the response. GasWise owns provider acquisition, quote eligibility,
and route and cost calculations. Keep the REST API and the web app unchanged.
Start inside the existing FastAPI deployment behind an off-by-default flag;
no additional container, model call, or custom UI.

## Scope

| User intent | Proposed behavior |
| --- | --- |
| Lowest verified card or cash price near a place | One `find_gas_prices` call; require a US location, fuel grade, and payment basis. Use existing location resolution and smart acquisition. Rank eligible quotes by observed pump price, not total trip cost. |
| Is it worth driving farther? | Fixture-tested tool using existing route-backed ranking for stops found in windows along a driving route. Use driver-provided gallons or default to 10; make time and fuel assumptions explicit. |
| Change gallons or move from cheaper to faster | Future rerank on the same snapshot with zero reacquisition. A different area, grade, or expired snapshot requires a fresh search. |
| Sync my garage, alerts, or saved settings | Not in scope. Browser settings do not implicitly sync with a remote agent. |

Website settings reviewed: vehicle-derived fuel grade and EPA MPG, fuel quantity,
search radius, money/time/balanced (time value), cash/card, estimated fuel cashback,
Costco membership, and TOP TIER preference. Preserve their meanings: a membership
is opt-in, a cashback estimate is not a pump discount, and a TOP TIER tie-break
must not turn a higher pump price into the lowest price. Read vehicle and payment
preferences only when a user deliberately supplies them; never request a VIN or
plate for price lookup or pull private browser storage into the connector.

## Scenario: Downtown Los Angeles to San Gabriel

User: "I'm in DTLA and heading to San Gabriel. Where is the best-value stop for gas?"

1. Interpret this as an on-route stop, not a radius search around the origin.
   Keep both places. If neighborhood centers are enough for an approximate result,
   disclose that; ask for a nearby cross street only if precision is material.
2. If the user's car is already known, confirm it has not changed. Otherwise ask
   for year/make/model or the fuel grade they want. Use the existing vehicle resolver
   and EPA configuration, not model inference from the vehicle name. If matching
   configurations agree on the grade but differ on MPG, ask only about the MPG-
   relevant configuration or accept user-entered MPG. If octane is not verified,
   don't turn Premium into an asserted manufacturer AKI requirement.
3. Do not prompt for gallons. Reuse a previously supplied quantity or assume 10 US
   gallons and label the estimate. Clarify cash/card only when missing. Reuse explicit
   preferences where supported; membership and cashback are not exported by this slice.
4. Once routing is available, acquire eligible prices once, then add real route
   costs through the existing smart routes workflow. Present the best-value stop
   and the quickest meaningful alternative, showing pump price, extra minutes,
   and estimated net savings. Do not use straight-line distance as driving time.
   If routing is unavailable, distinguish pump prices from any claim about best
   value or the fastest stop.

Suggested first prompt when a car is known: "Are you taking the E400 Coupe, and
paying cash or by card?" If the user only answers one part, retain it and ask only
for what still matters. The fixture exercises location resolution, acquisition, and
routing/ranking, but not assistant dialogue, live mapping, or vehicle identification
in a host. Vehicle resolution and location resolution already have GasWise API
endpoints; do not implement a second vehicle catalog or geocoder.

## Bounded discovery on driving routes

MCP can opt in to the new corridor service. It samples the provider's driving
geometry rather than connecting the trip endpoints with a straight line, and
passes each window to the existing normalized price source. It deduplicates
overlapping windows and hands the surviving quotes to the same eligibility,
detour, and ranking engine used by GasWise. The origin-radius rule is replaced
only for corridor rows already screened by the internal provider. The website opts in through the existing smart-search contract; see the
[website pricing spec](../../specs/pricing/smart-search.md#along-route-sampling).

- One baseline geometry call, at most five radius windows, and at most five
  stations routed. The window radius is five miles. Under the cap, centers are
  spaced no more than five driven miles apart; longer trips are sampled farther
  apart and explicitly marked partial. Provider failures also mark coverage
  partial. No promise of exhaustive station inventory or guaranteed pump prices.
- A missing driving shape falls back to the labeled origin-only lookup in the
  agent tool, not to an invented straight-line corridor. Missing detour routes
  do not count as compared stops.
- The authorized Google Routes adapter can request GeoJSON and baseline cost in
  a single call. This patch does not enable the default-off live flag.
  The existing website route adapter does not provide a supported geometry contract.
- The live composition must supply explicitly authorized quote providers and
  use the existing application quota/coalescing controls. Local fixtures are
  synthetic, never a substitute for live quotes.

## Tool contract proposal

Inputs: location (US ZIP or confirmed locality), fuel grade, and payment basis;
optional bounded radius and result cap. Resolve ambiguous place names with a follow-up
rather than guessing. Send no precise home address when a ZIP will do. Initial defaults:
5 mi, at most 5 rows, no routing, no forced refresh, no membership-only quotes without
explicit membership, no unknown payment, no inferred octane. "Premium" is a grade,
not proof of 91 AKI. Use strictly verified numeric octane if later exposing that filter.

Use `SmartSearch` via the existing operation guard and service, with routing off.
Do not assume `SmartResult.ranking` is populated for a price-only request. Apply
GasWise's existing quote selection policy to the snapshot, then order the eligible
rows by decimal price. Keep the source/payment columns from the selected quote,
not another source's conditions. Never send the entire provider payload, raw
snapshot or internal signature to a model. Keep snapshot successor tools out of v1.

Return exact decimal `price_per_gallon` strings (USD/US gal), station identity,
location label, fuel grade, payment basis, source attribution/link where permitted,
price report timestamp distinct from retrieval timestamp, freshness and coverage.
Exclude stale or unverified quotes from verified-price ranking. Distinguish
no matching quotes, partial coverage, ambiguous location, and source unavailable;
never substitute regional averages, expired prices, or synthetic demo data.
Across-source results are the lowest qualifying observed quotes, not a guarantee
about every station in the area or the current pump display.

## Public deployment gate

Use an explicit allowlist of sources cleared for connector redistribution, enforced
before acquisition as well as when projecting results. Do not reuse web credentials,
the existing service token, or private frontend proxy access as public MCP auth.
Use scoped connector access, input limits, existing concurrency controls, and a
per-client quota; do not publish backend admin routes. Before rollout, confirm source
terms, attribution and cache obligations, and verify bounded resource use on the
existing production footprint. Sending a real location to providers is not part
of fixture verification. Merging to main triggers deployment.

## Acceptance

- Compare a fixture's eligible card/Premium results through GasWise and MCP;
  price, timestamps, source, and ordering match the same observed quotes.
- A cheaper cash price, inferred/unknown payment, stale quote, or inactive
  membership offer cannot win an exact card query.
- No coverage, partial source failure, and no exact matches produce different
  results. Demo and regional averages never appear as pump quotes.
- One acquisition, zero route requests for price-only, strict input validation,
  and no broad provider payload, account identifiers, or service tokens in output.
- Inspect MCP tool discovery and call on fixtures, then verify a private ChatGPT/Dot
  session invokes the tool before claiming host support. Test other hosts separately.

## Local fixture verification

Use an isolated development checkout. The prototype leaves runtime dependencies,
the API router, and Docker untouched. Inside `backend/`:

```sh
uv sync --locked
uv pip install 'mcp==1.30.0'
.venv/bin/pytest -q tests/integrations
```

For a manual MCP client, configure stdio with the checkout's
`backend/.venv/bin/python`, arguments `-m tests.fixtures.agent_price_server`, and
working directory `backend/`. For corridor comparison use module
`tests.fixtures.agent_corridor_server`; `tests.fixtures.agent_route_server`
tests nearby-only comparison. List tools and call `find_gas_prices` with ZIP
`90012`, fuel `premium`, and payment `credit`. Two explicitly synthetic prices
should come back in ascending order; no other location is supported by the fixture.
In the combined server, call `compare_gas_stops_on_route` with
origin `DTLA`, destination `San Gabriel`, payment `credit`, fuel `premium`
and `mpg: "25"`. Omit gallons and expect `gallons_basis: default_10`. The
bent-road fixture chooses a cheaper station beyond the original radius and
rejects a cheaper station outside the corridor. Prices and routes are artificial;
GasWise calculates costs and ordering. Neither the fixture nor the MCP adapter is wired into the production service.
No public endpoint, host installation, or real quote verification is implied.

## Handover

- Base: `5015bfa29d940a46a4d573d2c5bfab84177a9e09`; working branch:
  `work/gaswise-connector` (local only).
- Added the quote projection, one typed MCP tool, a synthetic-only stdio entry
  point, and filter/contract/transport tests. Added the route tool composition using
  existing location and smart-search contracts, with a fixture-backed integration
  test and MCP call. Added capped corridor discovery and an opt-in geometry method
  on the existing Google Routes adapter. The website now opts in through its existing trip form, and renders the search
  coverage from the signed response. The nearby mode and REST URLs are unchanged.
- Added guarded live acquisition (`backend/gaswise/integrations/live.py`) and an off-by-default Streamable HTTP MCP endpoint (`POST /v1/connector/mcp` in `backend/gaswise/api/connector.py`) gated by `GASWISE_AGENT_CONNECTOR_ENABLED`, a dedicated `GASWISE_AGENT_CONNECTOR_TOKEN` (separate from `GASWISE_API_TOKEN`), and `GASWISE_AGENT_CONNECTOR_ALLOWED_SOURCES`.
- Next: configure `GASWISE_AGENT_CONNECTOR_ALLOWED_SOURCES`, `GASWISE_AGENT_CONNECTOR_TOKEN`, and `GASWISE_AGENT_CONNECTOR_ENABLED=true` on a permitted live environment, verify live route/price coverage and provider budgets, and verify host invocation in Dot/ChatGPT before claiming live host support.
