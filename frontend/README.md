# GasWise frontend

Mobile-first decision screen for the GasWise API: open it, and it answers which station is worth driving to for your car, fill amount and priority. Design and scope follow [the frontend plan](../docs/design/frontend-plan.md).

## Run

The dev server proxies `/api` to the backend and injects the service token server-side. Configure the server-only token explicitly in the process environment or `frontend/.env.local` (`GASWISE_API_TOKEN=...`); the frontend never reads the backend filesystem. It never enters the browser bundle. Do not use a `VITE_` prefix for it.

```sh
npm install
npm run dev                                         # proxies to the live backend at http://127.0.0.1:8000
GASWISE_API_URL=http://127.0.0.1:8001 npm run dev   # e.g. a demo-mode backend
```

Synthetic data without quota: start the backend from the repository root, where no `.env` is loaded, so it runs in demo mode:

```sh
uv run --project backend uvicorn gaswise.main:app --port 8001
```

`.claude/launch.json` defines both (`backend-demo`, `frontend-demo`). In development the location error screen offers a downtown Los Angeles fallback for browsers without location access.

## Checks

```sh
npm test            # vitest: formatting, confidence, breakdown, request mapping, screen flows
npm run typecheck
npm run lint
npm run build
npm run gen:api     # regenerate src/api/schema.d.ts from contracts/openapi.json
```

## Languages

English, Traditional Chinese (zh-TW), Simplified Chinese (zh-CN), and Spanish. Browser default follows the first supported language in browser preference order: `zh-Hans`, `zh-CN`, `zh-SG`, and bare `zh` use Simplified Chinese; `zh-Hant`, `zh-TW`, `zh-HK`, and `zh-MO` use Traditional Chinese; `es-*` uses Spanish and `en-*` uses English. Unsupported languages fall back to English. Explicit Chinese script subtags take precedence over region. The Browser default option also follows browser language changes during a session. A manual Settings choice is saved across reloads and takes precedence until Browser default is selected again. First-time setup and Settings use two panels on desktop and stack on mobile. Copy lives in `src/i18n/` with English as the source catalog; the other catalogs are type-checked for missing keys and tested for matching placeholders. Backend vehicle prompts are not shown verbatim: the picker translates by `answer_field` and enum values, while years, models and engine options stay as EPA data. Source opening labels such as "Closes 10 PM" are English upstream text, so other languages show the translated open/closed state instead. Prices stay in USD per US gallon.

## Location

GasWise uses the browser Geolocation API once per search; there is no address lookup. On first use it explains why before the browser prompt appears (the request starts from a tap). With permission already granted it locates straight away; when denied it explains how to re-enable it. Geolocation needs a secure context: `localhost` works, but a phone opening the dev server over a LAN IP needs HTTPS. The in-app preview browser in Claude Code always denies location, so development builds offer a downtown Los Angeles fallback.

## How it talks to the API

| User action | Request | Upstream cost |
| --- | --- | --- |
| Open app, Refresh | `POST /v1/smart/search` with `calculate_routes: true`, `route_limit: 10` | One acquisition and up to 10 routes |
| Change gallons, priority, payment, Costco, unconfirmed prices | `POST /v1/smart/rerank` with the held snapshot | None |
| Change vehicle or fuel | New search | One acquisition |

There is no polling, background refresh or GPS-driven re-search. The signed snapshot lives only in memory (it expires after 10 minutes; a 409 shows a refresh prompt). `localStorage` holds only preferences.

Priority maps to `time_value_per_hour`: Save money 0, Balanced 15, Save time 30 USD per hour. The headline uses backend decision status, freshness and quote quality (`src/entities/recommendation/recommend.ts`). Estimated routes, unknown payment or hours, stale or disputed prices and missing timestamps are cautions. Coverage counts describe how many stations have usable prices. A single source is neutral; agreement across sources and confirmed open hours show as positive signals. Anything below high relabels the pick "Best among verified prices".

The headline card shows the compared total as fuel purchase plus the fuel burned driving to the station (round trip, or the detour on a route), then money and time against the opposite extreme (quickest or cheapest) with the implied hourly rate.

## Design

Design read: a mobile-first decision tool for drivers about to refuel, trust-first and numeric, built with Tailwind v4 and hand-built components. Taste-skill dials: VARIANCE 3, MOTION 3, DENSITY 6. Warm ivory, light only, per product direction. One neutral family, ink for primary actions, sage for savings, amber only for limited confidence. Geist with tabular figures, Phosphor icons, no emoji or em dashes. Radius rule: containers 20px, controls 14px, chips full. Motion is limited to state feedback and respects `prefers-reduced-motion`.

## Production

### Analytics

The dedicated `GasWise` GA4 property uses `GasWise Web` (stream `16126067526`),
Measurement ID `G-C9VZE31GQK`, Los Angeles reporting time and USD. The public ID is
not a service credential. `public/analytics.js` loads Google tag only on
`gaswise.wayneclub.com`, once per page load, outside React's StrictMode lifecycle.
The gateway permits the Google Analytics endpoints required by its CSP without
allowing inline executable scripts or eval.

Enhanced measurement is disabled in the stream. The tag records standard page
measurement; no custom vehicle, location, fuel-search or parts events are sent.
Queries/fragments are removed from page/referrer URLs. Cookies use the GasWise
hostname and `gaswise` prefix. Google signals, advertising personalization and
advertising consent are disabled. This is basic analytics without a visitor
consent interface; add a consent solution if consent-gated collection is required.

### Search visibility

`index.html` includes the title `GasWise — Fuel smarter. Save more.`, a search
description, the production canonical URL, Open Graph/Twitter metadata with a
1200x630 sharing image (`public/og-image.png`) and
WebSite/WebApplication JSON-LD. These are present in the initial HTML response.
`public/robots.txt` permits the public site and excludes API crawling;
`public/sitemap.xml` lists the single public URL (tabs and settings have no
separate URLs). `public/llms.txt` summarizes the product, its coverage and its
limits for AI assistants; update it when those change. Vite copies these files and
`favicon.svg` into `dist/`; the gateway
serves text and XML with the corresponding content types.

After deployment, verify `/`, `/robots.txt`, `/sitemap.xml` and `/llms.txt` over public HTTPS.
The Google Search Console URL-prefix property `https://gaswise.wayneclub.com/` is
verified through the `wayneclub.com` DNS record, so keep that TXT record. The
sitemap was submitted on 2026-12-30, when the homepage was already indexed. After
major homepage changes, request indexing again with URL Inspection. Metadata and a sitemap
help discovery; Google controls indexing, timing, titles and snippets.

A runnable same-origin gateway is included. With the backend on port 8000:

```sh
npm run build
npm start                  # http://127.0.0.1:4173
npm run test:gateway       # authentication, origin, traversal and rate-limit checks
```

`server.mjs` serves only `dist/`, proxies only the app's POST endpoints, injects the service token server-side, rejects cross-origin submissions, caps request bodies and applies 30 requests/minute per connection address. The token comes from the process environment or `frontend/.env.local`; it never enters the bundle. Override `GASWISE_API_URL`, `HOST` or `PORT` explicitly. Local binding is the default. Public deployment requires an HTTPS reverse proxy and appropriate per-user access controls and quotas; this service-token gateway is not a multi-user identity system.

Location permission must be granted by the user in a supported browser. Loopback is a secure context; a phone visiting a LAN IP needs HTTPS. A responsive viewport test does not prove a physical phone GPS fix.

## Extended decision screen

- Payment includes All (`cash_or_credit`), Card and Cash. All compares known terms and retains the actual payment method on each price; unknown payment is a separate opt-in. Smart acquisition retains both GasBuddy cash/card variants with one source search.
- Google Maps is the default navigation app. Existing v1 test preferences are migrated once; later explicit navigation choices are preserved.
- Nearby station cards show confirmed-open discovered stations, including those without an eligible quote. Settings uses a separate page; the top location and vehicle context defaults to a compact summary. Backend coverage reports the exact representative quote and exclusion reason. Recommendation cards, comparison rows and nearby cards open a station detail sheet. Customer ratings and review counts are sourced separately from fuel-price confidence.
- On-route mode accepts destination coordinates in Settings and compares via-station routes against the direct trip. It searches near the origin, not the complete corridor. `smart/routes` can add costs to more eligible stations without acquiring prices again, up to 100 routes total.
- Vehicle selection accepts model text, VIN or US state/plate, with configuration confirmation when needed.
- The Parts tab searches AutoZone products by keyword and exact VIN/plate through `/v1/parts/search`, then checks each candidate against the vehicle. A second mode checks Amazon US product URLs through `/v1/parts/fitment`. Results distinguish verified fits, rejected products and cases needing confirmation; unavailable sources never become verified fits.
- Tabs keep the fuel session mounted, avoiding a new price acquisition when returning from Parts. VIN, plate and destination stay only in memory; saved preferences contain the EPA vehicle ID and general settings.

See [validation record](../docs/design/frontend-validation.md) for observed live results and remaining limits.

Fuel search samples five overlapping Maps website viewports inside an 8 km radius and compares every eligible station up to 100 routes. Closed and unknown-hours stations are excluded. Maps/GasBuddy responses remain bounded and cannot guarantee every station in the area.

Vehicle identification is managed in global Settings and reused by both tabs. Address/city/US ZIP lookup uses `/v1/locations/resolve` through Google Maps website HTTP search, explicit submit and bounded requests. It reuses the existing validated Maps session and does not call Places API or silently switch providers. Location and vehicle identifiers stay in memory. GPS permission is separate from successful coordinate acquisition; failures expose address/ZIP recovery. Destination settings accept the same location search.

Unspecified-payment quotes are included by default in the app. Credit/all-payment ranking applies the user-assumed $0.20/gal adjustment; cash mode adds none. `price_per_gallon` and evidence remain the original source quote, while `comparison_price_per_gallon` and `payment_price_adjustment` identify the estimate. This is not evidence that a station accepts cards or charges that surcharge. Users can disable estimated quotes in Settings. TOP TIER uses a compact text badge, not a large logo.

## Decision experience

With a recommendation available, fill controls collapse to a fuel/amount/payment summary. The green recommendation surface leads with the money/time trade-off, retains price confidence and payment provenance before navigation, and keeps details and cost breakdown available. Ranking amounts label whether they include time cost, fuel costs, or driving time.

Station addresses are buttons in recommendations, leaderboards, comparisons, nearby stations and details. Tapping copies the full source address, even when the displayed text is abbreviated, and shows localized feedback. A denied or unavailable clipboard exposes the complete address for manual selection. Parts without VIN/plate identity offers one vehicle setup action before showing the search form.

Validation: 89 frontend tests, production build, and local browser checks at desktop, 390px and 320px widths. Browser fuel checks used synthetic demo stations with a fixed test location; clipboard contents were read back after clicks in the recommendation, leaderboard and detail sheet. These checks do not establish production deployment or live upstream pricing.

### Search for a station missing from the rankings

The home page's **Search gas stations** field performs a new station-name/address search (for example, `west covina costco gas station`). Select a result with **Add to comparison**. This adds only that station to the existing signed price snapshot, keeping the original starting point, destination, fuel grade, fill amount, payment and membership settings. Up to five explicitly selected stations may exceed the nearby discovery radius. They remain visible in the comparison list; eligibility rules still apply, and unavailable prices or routes have explicit states.

`POST /v1/smart/stations/search` accepts the held snapshot/signature and search text (2–200 characters). `POST /v1/smart/stations/add` additionally accepts a `place_id` from those results, revalidates it against the cached provider search, collects prices around that station and calculates its route from the original trip. Both use the authenticated gateway and bounded operation runner. No client-supplied price or coordinate is trusted as a station result.

Nearby background price refresh retains manually added station quotes with their original source timestamps; it does not claim they were freshly checked. A new area/fuel/trip search resets the explicit comparison list. Existing snapshots require the matching backend contract, so deploy the backend before the frontend. No database migration is required; rollback both builds together if needed.

### Weak-network behavior

The production gateway negotiates gzip responses and compressed snapshot uploads; normal JSON remains supported. Searches long-poll revision changes instead of repeatedly downloading unchanged results. Unvisited tabs load on first use. A service worker caches only the public app shell, while the existing per-tab snapshot can restore the previous fuel comparison offline with an explicit stale-data notice. Optional background work and GPS updates are paced on constrained connections. See [the performance audit](../docs/design/weak-network-performance.md) for measurements, reproduction commands, compatibility and remaining limits.

### Offline station search and backend ownership

Use **Download offline search** after an online search. The backend verifies the signed snapshot and creates a bounded 24-hour package containing public station names/addresses, token-prefix postings, precomputed rankings, costs and travel times. This endpoint makes no provider requests. The package deliberately excludes the visitor origin/destination, vehicle identity and snapshot signature. The browser keeps one latest package in IndexedDB and supports explicit removal. Offline search only intersects the backend-built postings and keeps the backend record order. It displays the download's fuel/quantity/payment context, source price timestamps and an offline notice; it does not calculate new trips or prices. Uncached names/areas still require a connection.

The online comparison selector likewise selects `comparison_orderings` provided by the backend, instead of locally sorting financial results. Browser-only persistence, lookup and number formatting remain client responsibilities. `npm run check:architecture` rejects circular imports including type-only imports and rejects reaching into backend source/configuration. Frontend and backend containers can start independently; communication uses the versioned HTTP contract, with generated browser types committed to the frontend.
