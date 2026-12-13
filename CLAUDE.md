@AGENTS.md

# CLAUDE.md

Project-specific essentials for GasWise. Shared agent workflow and git safety rules are inherited from [AGENTS.md](AGENTS.md).

## Tech Stack

- **Backend**: Python 3.12+, FastAPI, `uv` (`backend/pyproject.toml`, `backend/gaswise/`). Entry point: `gaswise.main:app`.
- **Frontend**: React 19, TypeScript, Vite, Tailwind CSS v4, `oxlint`, Vitest (`frontend/package.json`, `frontend/src/`), plus Node HTTP gateway (`frontend/server.mjs`).
- **Database & Infra**: Optional PostgreSQL (`asyncpg`) for shared pricing cache; Docker Compose (`compose.yaml`, `infra/`).

## Architecture & Boundary Rules

- **Backend dependency direction**: `contracts/` → `domain/` → `services/` → `providers/` & `api/` & `app/`. Core rules and contracts must not import `app/`, `api/`, `services/`, or `providers/` (enforced by `backend/tests/app/`). See [docs/architecture/core/service-architecture.md](docs/architecture/core/service-architecture.md) and [docs/architecture/README.md](docs/architecture/README.md).
- **Frontend isolation**: `frontend/src/` must have no circular imports and no imports outside `frontend/` (enforced by `frontend/architecture.mjs`).
- **OpenAPI contract sync**: Backend schema changes require updating `contracts/openapi.json` (`cd backend && uv run python ../scripts/tooling/export_openapi.py`) and `frontend/src/api/schema.d.ts` (`cd frontend && npm run gen:api`).

## Domain & Data Invariants

- Decimal money is serialized as USD strings; volume is US gallons; timestamps are UTC (`price_updated_at` vs `fetched_at`).
- Upstream Google/provider content is not archived to disk by default; HTTP responses use `no-store`.
- See [docs/specs/pricing/backend-design.md](docs/specs/pricing/backend-design.md) and [docs/specs/README.md](docs/specs/README.md).

## Frontend & UI Rules

- Preserve warm ivory, sage, Geist typography, `20px` container radii, `14px` control radii, and Liquid Glass material boundaries in `frontend/src/index.css`.
- Verify narrow mobile and desktop rendering for UI changes. See [docs/design/frontend-design.md](docs/design/frontend-design.md) and [docs/design/README.md](docs/design/README.md).

## Coding & Documentation Conventions

- Python: `ruff` (`line-length = 110`). TypeScript/React: `oxlint` + `tsc -b`.
- Documentation rules, proposal lifecycle, and handover format: [docs/guides/development/documentation-workflow.md](docs/guides/development/documentation-workflow.md).
