# GasWise Documentation

> Status: current entry point for every agent. Last updated: 2026-12-13.

## Start Here (Every Task)

1. Identify your domain in the **Domain Map** below.
2. Read the domain's current behavior (`specs/`), code wiring (`architecture/`), and any UI rules (`design/`).
3. Check [proposals/README.md](proposals/README.md) for active work orders in that domain before starting new work.
4. Check `git status` before editing; another agent may own uncommitted changes.
5. When adding or editing docs, follow [guides/development/documentation-workflow.md](guides/development/documentation-workflow.md) and run `npm run docs:check`.

## Folders

| Folder | Owns | Index |
| --- | --- | --- |
| `specs/` | Current shipped product behavior, one doc per feature | [specs/README.md](specs/README.md) |
| `architecture/` | Current code structure, module boundaries, data flow, shared capabilities | [architecture/README.md](architecture/README.md) |
| `design/` | UI tokens, components, visual patterns, accessibility rules | [design/README.md](design/README.md) |
| `guides/` | Runbooks, development workflows, ops and deployment procedures | [guides/README.md](guides/README.md) |
| `proposals/` | Active designs and work orders ONLY (deleted once shipped) | [proposals/README.md](proposals/README.md) |
| `adr/` | Hard-to-reverse cross-module architecture decisions | [adr/README.md](adr/README.md) |

## Which Source Wins

1. **Code, schema, and tests** — running truth; fix stale docs in the same change.
2. **`specs/`, `architecture/`, `design/`** — each fact has exactly one owner.
3. **`proposals/`** — future/in-progress work only; never overrides current behavior.
4. **`AGENTS.md` / `CLAUDE.md`** — instructions and pointers, not facts.

## Domain Map

| Domain | Spec | Architecture / code | Active work |
| --- | --- | --- | --- |
| Pricing & Recommendations | [specs/README.md](specs/README.md#pricing--recommendations) | [backend/gaswise/domain/pricing/](../backend/gaswise/domain/pricing), [backend/gaswise/services/pricing/](../backend/gaswise/services/pricing) | [Agent connector](proposals/agent-connector/README.md) |
| Price & Route Providers | [specs/README.md](specs/README.md#price--route-providers) | [backend/gaswise/providers/](../backend/gaswise/providers) | None |
| Vehicles & Fuel Assessment | [specs/README.md](specs/README.md#vehicles--fuel-assessment) | [backend/gaswise/domain/vehicles/](../backend/gaswise/domain/vehicles), [backend/gaswise/services/vehicles/](../backend/gaswise/services/vehicles) | None |
| Parts & Fitment | [specs/README.md](specs/README.md#parts--fitment) | [backend/gaswise/providers/parts/](../backend/gaswise/providers/parts) | None |
| Frontend & Gateway | [design/README.md](design/README.md) | [frontend/src/](../frontend/src), [frontend/server.mjs](../frontend/server.mjs) | None |
| Platform & Operations | [architecture/README.md](architecture/README.md) | [backend/gaswise/app/](../backend/gaswise/app), [infra/](../infra), [scripts/](../scripts) | [Architecture V2](proposals/architecture-v2/README.md) |
