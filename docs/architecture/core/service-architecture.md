# Python package structure and extension

> Status: current. Last updated: 2026-12-15.

GasWise organizes Python source by responsibility, then by domain or upstream source. The package root contains only `main.py` and `__init__.py`. `gaswise.main:app` remains the deployment entry point.

```text
backend/
├── gaswise/
│   ├── main.py
│   ├── modules/                # Ports, repositories, acquisition, recommendation, trips, vehicles, parts and alerts
│   ├── workflows/              # Smart search orchestration and route evaluation
│   ├── integrations/           # Agent price/route/MCP connector prototypes
│   ├── infrastructure/         # Provider runtime, request/job metrics and SQL timing
│   ├── shared/                 # Provider error classes
│   ├── app/                    # Settings, dependency container, composition/lifecycle
│   ├── api/                    # HTTP routes (system, recommendations, smart, sources, history, alerts, locations, vehicles, parts, quality, operations)
│   ├── contracts/              # Common, alerts, offline, pricing, quality, smart, sources, vehicles and parts schemas
│   ├── domain/
│   │   ├── ports.py            # Provider capabilities and errors, including notification delivery errors
│   │   ├── pricing/            # Comparison, ranking, identity, fuel costs, grade policy, GasBuddy brands, alerts, batch/cache/collection policies
│   │   ├── vehicles/           # Compatibility exports for vehicle domain rules
│   │   └── validation/         # Pure shared URL validation
│   ├── services/
│   │   ├── pricing/            # Search, source merge, progressive jobs, collection DTO bindings, shared cache, alerts, signer
│   │   └── vehicles/           # Compatibility exports for vehicle application services
│   └── providers/
│       ├── storage/            # PostgreSQL repositories, transaction scopes and migrations
│       ├── pricing/            # Registry, aggregation, generic feeds, demo and AAA
│       ├── gasbuddy/           # Feed/web adapters, sessions, optional browser
│       ├── google/             # Places, Maps website prices, routes, session renewal
│       ├── waze/               # Provider, venue details and protocol
│       ├── vehicles/           # EPA, NHTSA, plate lookup, specifications and Hertz
│       ├── parts/              # Retailer/manufacturer/product adapters, fitment and retailer search
│       ├── notifications/      # Telegram collection alerts and Web Push delivery
│       └── http/               # Shared anonymous, egress pool, and session HTTP transports
└── tests/
    ├── app/                    # Runtime ownership and package boundary tests
    ├── pricing/                # Ranking, comparison, fuel, identity and smart flow
    ├── vehicles/               # Vehicle/VIN/plate/fuel/specification behavior
    ├── parts/                  # Fitment, interchange and manufacturer behavior
    ├── providers/              # Source-specific tests, grouped by source
    ├── support/                # Shared fake providers, records and path helpers
    ├── fixtures/               # Captured offline input data
    └── conftest.py             # Isolate local/live environment configuration
```

Executable diagnostics and research scripts are separately organized under `scripts/`; see the [script index](../../../scripts/README.md). Captured research outputs and upstream assets remain under `artifacts/`.

## Dependency direction

`app/bootstrap.py` constructs concrete providers and services and owns their lifetime. `api/` receives dependencies through FastAPI's `Depends` and invokes application operations. `services/` coordinates workflows; `domain/` owns rules and capabilities. Providers translate upstream protocols into contracts and can reuse domain rules. Contracts depend on other contracts and pure validation.

Core rules and contracts must not import app wiring, HTTP routes, services or providers. Providers must not import services or app wiring. Services must not import app wiring, HTTP routes or providers: they reach adapters only through `domain/ports.py` protocols injected by `app/bootstrap.py`. HTTP routes must not import providers. Architecture tests enforce these boundaries, including imports inside functions.

Vehicle rules and selection workflows live in `modules/vehicles/domain` and `application`. The search workflow calls the public fuel queries. The catalog receives only the vehicle repository. `modules/parts/adapters` parses product and manufacturer HTML. The fitment domain evaluates normalized identity, engine restrictions, catalog evidence and conflicting retailer results. Supplier requests remain in `providers/parts`.

`modules/alerts` owns policy, installation authorization, watches, inbox and delivery orchestration. Bootstrap injects its PostgreSQL adapter directly alongside encryption and push delivery. The old vehicle, alert and parts import paths remain compatibility exports.

Pricing search keeps I/O and math apart: `services/pricing/search.py` fetches routes, while `domain/pricing/ranking.py` scores, compares and orders candidates without I/O. `services/pricing/source_gate.py` owns per-source caching, request coalescing, concurrency slots and circuit breakers; `services/pricing/source_merge.py` merges each source into one station list. `domain/pricing/cache_port.py` defines the shared pricing-cache store port, implemented by `providers/storage/postgres.py` and used by `services/pricing/shared_cache.py`. `domain/pricing/acquisition_context.py` holds the context variables that tell transports, request budgets and collection logs whether a fetch is foreground or background, its purpose and its egress lane. Background workers set them together with `with acquisition(...)`, never as separate set/reset pairs.

Choose a module's location based on its responsibility. Domain rules belong under `domain/<domain>/`; orchestration under `services/<domain>/`; remote parsing/requests under `providers/<source>/`. Tests belong in the corresponding area, and reusable test data/fakes belong in `tests/support/`. Do not import helpers from other test cases.

## Contracts and imports

Import contracts directly from their domain, for example:

```python
from gaswise.contracts.common import Point, Station
from gaswise.contracts.search import RankOptions, Search
from gaswise.contracts.vehicles import VehicleProfile
from gaswise.domain.ports import PriceSnapshot, ProviderError
```

The former flat `gaswise.models`, `gaswise.settings`, `gaswise.service`, `gaswise.smart` and flat provider paths have been removed. Repository source, diagnostics, tests and patch targets use the classified paths. Python consumers importing those former internal modules must update their imports. Public HTTP paths, request/response schemas, authentication, status codes and SSE events remain compatible.

The `workflows/smart_search` package coordinates input resolution, candidate acquisition, routes, regional averages, ranking and signed delivery. The service supplies provider and cache operations. Both search paths use `SearchContext` and `evaluate_routes`. The shortlist preview orders estimates without building strategy cards or break-even details. Signed reranks use a location index over held routes and never acquire new data.

Pure ranking, fuel and brand rules live in `modules/recommendation`, and geometric route estimates in `modules/trips`. Legacy pricing imports delegate to their public queries. The dependency tests enumerate remaining bridges to contract models, pricing comparison, offline ordering and existing exceptions.

`Search` and smart reranking share `RankOptions`; payment, membership, octane, freshness, strategy and purchase parameters have one definition.

## Add or replace a dependency

For a normalized HTTPS feed, configure `GASWISE_PRICE_SOURCES`. For a new protocol, implement the capability in `domain/ports.py`, put the adapter in the relevant provider folder, and register it in `app/bootstrap.py`:

```python
registry.register("new_source", adapter, timeout_seconds=15)
```

Every station must identify the registered source. Collection retains per-source deadlines, provenance checks and failure isolation. An all-source failure raises an explicit error. Registration integrates normalized collection and recommendations; smart inventory matching remains an explicit workflow with upstream-call accounting. A new smart acquisition strategy needs a workflow change or a replacement smart service. Routing selection remains independent of price registration.

Existing `create_app(..., provider=..., vehicle_provider=..., vin_provider=..., plate_provider=...)` injection arguments continue to work. An alternate runtime can pass `service_factory`, an async context manager accepting `(Settings, ProviderOverrides)` and yielding `Services`. It owns its resources and cleanup.

Request dependencies can use FastAPI overrides:

```python
from gaswise.api.dependencies import get_services

app.dependency_overrides[get_services] = lambda: fixture_services
```

Settings and container definitions are in `gaswise.app.settings` and `gaswise.app.runtime`. State remains at `app.state.services`, `app.state.settings` and `app.state.operations`. Construction patch targets are in `gaswise.app.bootstrap`; SSE sleeping is in `gaswise.api.recommendations`.

## Lifetime and operation policy

The composition root uses `AsyncExitStack` for both HTTP clients and registers cleanup immediately after construction. It closes in-flight smart tasks, then the price worker, then clients. Partial-startup failure also releases acquired resources.

One `api.operations.OperationRunner` is shared per app. Saturation returns 429 with `Retry-After`; provider failures return 502 and deadlines return 504. Success, errors, cancellation and deadlines return capacity. Smart reranking retains its 409/422 mapping and makes no acquisition calls. SSE validates the first snapshot before returning 200 and acquires capacity only during each search.

`providers/http/httpx_public.py` shares bounded anonymous reads between specifications and parts. It removes inherited authentication headers, disables redirects and always closes responses. Curl transport and authenticated Maps/Waze policies remain separately selectable.

## Provider runtime

`app/capabilities.py` binds station discovery, fuel quotes, regional prices, routing, vehicle catalog, parts catalog and fitment evidence to existing adapters. Smart search receives one gate from this registry. Its execution port scopes the acquisition purpose and acquires the source slot when work actually starts, including deferred refreshes. The gate handles cached calls and coalescing. HTTP request budgets remain at the transport boundary.

`infrastructure/provider_runtime/` owns gate, cache, breaker, request budget, egress, context variables and PostgreSQL response/limit operations. Legacy imports re-export the same objects. The PostgreSQL adapter temporarily imports three existing policy and cache types tracked by the architecture test. Proxy mode builds only the pooled clients, with separate Maps and Waze cookies.

## Background acquisition

The composition root injects `AcquisitionPorts` into the base, demand and patrol workers in `modules/acquisition/application/`. They use the same provider execution gate, cache and adapters as foreground search. The legacy pricing service files bind provider query schemas and the base catalog. The gate forwards foreground demand to the persistent scheduler. The services container owns status access independently of smart search. See [persistent demand](../caching/shared-pricing-cache.md#persistent-demand-driven-warming) for lease and retention rules.

### Foreground capacity

The API and workers run together. They share one PostgreSQL pool (2–10 connections), provider sessions and caches. `run_in_background` and the job decorator mark worker tasks and their children. The pool limits background checkouts to three, leaving seven available for requests. Foreground operations can use all ten. The background gate and pool checkout each time out after ten seconds.

Before the first checkout of a job and before saving newly acquired prices, workers yield to foreground database activity until three milliseconds of quiet or a 50 ms deadline. This happens outside transactions. Lease renewals and releases still respect the slot limit. Background Maps and Waze requests take at most two of eight and one of two shared provider slots respectively. GasBuddy retains its separate background slot.

Stale reads schedule at most eight distinct optional refreshes. Excess keys wait for a later read without a queued task or lease. Tasks start in an isolated context and claim inside the task. Optional refresh and base fetch deadlines are 180 and 600 seconds respectively. Shutdown cancels and awaits workers before their dependencies close. Interrupted deliveries can be retried, so external notification delivery remains at least once.

## Observability

The ASGI middleware generates a fresh `X-Request-ID` and times the full response. A context variable carries per-request or per-job counters through concurrent calls. Smart searches record discovery, routes, averages and ranking. Base jobs time fetch and step. Provider counts measure gated loads, not the HTTP requests inside a load. The pool wrapper separates admission plus checkout time from SQL calls, excluding transaction control.

The container disables Uvicorn access logs. JSON metrics include generated IDs, fixed stages, numeric counters and exception classes. Empty polling cycles are sampled at 1/256. The lifespan task samples event-loop lag every 30 seconds. Production compose rotates container logs at 10 MB with three files. Use `scripts/diagnostics/host_resources.sh` manually on the host for resource auditing.

## Verification

Run from `backend`:

```sh
uv run pytest -q
uv run pytest tests/vehicles -q
uv run pytest tests/providers/gasbuddy -q
uv run ruff check gaswise tests
uv run python ../scripts/tooling/export_openapi.py
```

Source and test relocation preserved all 468 existing tests. Five package-boundary/import checks were added, bringing the suite to 473 passing tests. Ruff and formatting checks pass. The exported OpenAPI contract is unchanged. A built wheel also passes cold startup, health, synthetic recommendations and source discovery with browser imports blocked. Verification uses mocked or synthetic providers and makes no live or paid provider calls.

The generic Git ignore rule for `parts/` is now anchored to `/parts/`, so classified parts source and tests are included in version control and wheel packaging.

## Browser / backend independence and offline presentation

The frontend builds using its own Node dependencies and committed generated API types. It never imports backend source or reads backend `.env`; the gateway URL/token are explicit server-side configuration. Both development and production Compose files allow either container to start independently. Backend availability is an HTTP state handled by the browser/gateway, not a prerequisite for serving the app shell. Deployment still validates both services and retains the existing rollback.

`contracts/openapi.json` is exported from the backend and generates `frontend/src/api/schema.d.ts` as a one-way contract artifact. CI regenerates both and checks for drift, type-checks the frontend, rejects all browser import cycles (including type edges), and rejects backend module cycles and invalid layer imports. Leaf modules own location, vehicle identity and station-summary types so persistence/utilities do not import UI/hooks merely for types.

Eligibility, membership/brand exclusions, trip costs, recommendation strategy, comparison orderings and offline packages are backend responsibilities. `POST /v1/smart/offline-pack` validates the held signed snapshot, ranks up to 250 cached records using the existing backend rules and builds a token-prefix index without fetching providers. The offline DTO excludes the user origin/destination, credentials and signature. The browser persists that public presentation package for 24 hours; it only performs indexed retrieval, preserves supplied order and formats the supplied values. It cannot rerank a new origin or settings while disconnected. Package metadata makes its original fuel/quantity/payment context and stale/offline status explicit.

Full source graphs are checked without allowing cycles to hide behind dynamic/type-only imports. CI entry points: `npm run check:architecture` and `tests/app/test_package_boundaries.py`.
