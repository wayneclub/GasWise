#!/usr/bin/env bash
# Run the same checks as the CI "test" job on a clean copy of a commit.
# A clean copy is the point: untracked local files (backend/.env, build output)
# must not let a check pass here and fail in CI.
#
#   scripts/tooling/preflight.sh            # checks HEAD
#   scripts/tooling/preflight.sh <commit>   # checks that commit
#   PREFLIGHT_DOCKER=1 ...                  # also build and smoke-test the containers
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
REV="$(git -C "$ROOT" rev-parse "${1:-HEAD}")"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/gaswise-preflight.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

step() { printf '\n\033[1m== %s\033[0m\n' "$*"; }

step "Exporting ${REV:0:12} to a clean tree"
git -C "$ROOT" archive "$REV" | tar -x -C "$WORK"
# Generated-file diffs below need a git baseline of exactly this commit.
git -C "$WORK" init -q && git -C "$WORK" add -A && git -C "$WORK" -c user.name=preflight -c user.email=preflight@localhost commit -qm base

step "Backend: tests, lint, OpenAPI contract"
(
  cd "$WORK/backend"
  uv sync --locked --quiet
  uv run pytest -q
  uv run ruff check gaswise tests
  uv run python ../scripts/tooling/export_openapi.py
  git diff --exit-code -- ../contracts/openapi.json
)

step "Documentation"
(cd "$WORK" && npm run --silent docs:check)

step "Frontend and gateway"
(
  cd "$WORK/frontend"
  npm ci --no-audit --no-fund --loglevel=error
  npm run check:architecture
  npm run typecheck
  npm run lint
  npm test
  npm run build
  npm run test:gateway
  npm run gen:api
  git diff --exit-code -- src/api/schema.d.ts
)

if [ "${PREFLIGHT_DOCKER:-0}" = 1 ]; then
  step "Containers: build and smoke test"
  (
    cd "$WORK"
    export GASWISE_API_TOKEN=ci-smoke-only GASWISE_PORT=8080 COMPOSE_PROJECT_NAME=gaswise-preflight
    trap 'docker compose down >/dev/null 2>&1 || true' EXIT
    docker compose build
    docker compose up -d --wait --wait-timeout 120
    python3 scripts/tooling/smoke_containers.py
  )
fi

step "Preflight passed for ${REV:0:12}"
