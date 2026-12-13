# Architecture Index

> Status: current index of code structure and boundaries. Last updated: 2026-12-13.

This folder owns **current code structure, module boundaries, data flow, and shared capabilities**.

## Core Architecture

- [Service architecture](core/service-architecture.md) — Python package layout, dependency direction, contracts, and extension points
- [Frontend architecture policy](../../frontend/architecture.mjs) — Automated frontend module isolation and cycle check
- [Shared pricing cache](caching/shared-pricing-cache.md) — PostgreSQL shared pricing cache, leases, and adaptive daily allowance
- [Search cache architecture](caching/search-cache-architecture.md) — Search caching layers and invalidation
- [Search ranking and scale](caching/search-ranking-and-scale.md) — Ranking pipeline and scaling characteristics
- [Price cache and coverage](caching/price-cache-and-coverage.md) — Cache coverage, station targets, and refresh policies

## Provider & Operational Architecture

- [Inventory discovery](caching/inventory-discovery.md) — Station inventory discovery pipeline
- [Upstream reachability](providers/upstream-reachability.md) — Upstream reachability and egress constraints
- [Provider recovery](providers/provider-recovery.md) — Provider cooldowns and recovery behavior
- [Waze API research](providers/waze-api-research.md) — Waze protocol details and venue endpoints
- [SoCal base research](caching/socal-base-research.md) — SoCal base collection cells and sampling
- [Batch architecture audit](reviews/2026-10-25-batch-architecture.md) — Historical point-in-time audit snapshot
