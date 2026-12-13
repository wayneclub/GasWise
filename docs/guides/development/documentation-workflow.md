# Documentation Workflow & Multi-Agent Handover

> Status: current development standard. Last updated: 2026-12-13.

## One Owner Per Fact

Every fact MUST have **exactly one owner**. Never duplicate behavior specs, architecture diagrams, or UI rules across multiple docs; link to the owner doc instead.

### Routing: Split by Kind, Not by the File You Have Open

| Fact kind | Owner folder |
| --- | --- |
| Shipped product behavior, API semantics, user-visible rules | `docs/specs/` |
| Code structure, module boundaries, data flow, caching/DB wiring | `docs/architecture/` |
| UI tokens, components, responsive/accessibility patterns | `docs/design/` |
| Runbooks, dev/ops/deployment procedures | `docs/guides/` |
| In-progress designs, work orders, multi-agent handover state | `docs/proposals/<topic>/` |
| Hard-to-reverse cross-module decisions | `docs/adr/` |
| Point-in-time test counts, run dates, session logs | Commit message only |

## New Document Rules

1. Every doc (except ADR templates and numbered ADRs) MUST open with `# Title` followed within the first 6 lines by `> Status: <current | active work>. Last updated: YYYY-MM-DD.`.
2. Add the new doc to its folder `README.md` index in the same change.
3. Use RFC-style keywords (`MUST`, `SHOULD`, `MAY`, `NEVER`) for normative rules and keep prose concise.
4. Respect per-folder line budgets (`specs/` 250, `architecture/` 250, `design/` 220, `guides/` 320, `proposals/` 600); split oversized docs by topic.
5. `specs/`, `architecture/`, `design/`, and `guides/` MUST NOT contain handover headings, `✅` / `[x]` checklists, test-count claims, or dated headings.

## Proposal Lifecycle

1. Create `docs/proposals/<topic>/README.md` (or `<topic>.md`) with status `active work` and register it in [../../proposals/README.md](../../proposals/README.md).
2. After each shipped slice, fold the new behavior into `docs/specs/`, `docs/architecture/`, and `docs/design/`.
3. When the work is complete, delete the proposal directory and remove its row from [../../proposals/README.md](../../proposals/README.md) (`git log` preserves history).

## Multi-Agent Handover Rules

- **Ownership belongs to the feature, not an agent.** Continue an existing proposal instead of creating a parallel one.
- **Before taking over**: confirm the previous agent has stopped, then read the active proposal, `git status`, `git diff`, and relevant tests. **NEVER** discard or overwrite uncommitted WIP.
- **Milestone handover**: update the active proposal's `## Handover` section at every meaningful milestone with:
  - Branch / worktree and base commit
  - Changed files
  - Done vs. not done
  - Key decisions made
  - Tests run and exact observed results
  - Known issues or blockers
  - **The exact next action** so the next agent can resume without conversation history

## Git & Shared Resource Rules

- **Read-only vs. mutating commands**:

| Purpose | Read-only (safe anytime) | Mutating (only on files you own) |
| --- | --- | --- |
| Docs check | `npm run docs:check` | — |
| Backend lint | `cd backend && uv run ruff check gaswise tests ../scripts` | `uv run ruff check --fix` / `uv run ruff format` |
| Backend tests | `cd backend && uv run pytest -q` | — |
| Frontend arch/types/lint | `cd frontend && npm run check:architecture && npm run typecheck && npm run lint` | `npx oxlint --fix` |
| Frontend tests | `cd frontend && npm test && npm run test:gateway` | — |
| OpenAPI / TS client | `git diff --exit-code -- contracts/openapi.json` | `export_openapi.py`, `npm run gen:api` |

- **Shared local services**: if running `compose.yaml` locally (`GASWISE_PORT=8080`) or a shared PostgreSQL container (`postgres:5432`), verify whether another session is using the container before restarting or wiping volumes.
