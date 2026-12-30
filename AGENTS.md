# AGENTS.md

Single source of truth for all AI agents (Antigravity, Claude Code, Codex, Cursor) working in GasWise. Keep this file concise: constraints and pointers only. Detailed rules live in `docs/`.

## Start Protocol (Every Task)

1. Read [docs/README.md](docs/README.md) → find the relevant domain → read its `specs/` (current behavior), `architecture/` (code structure), and any active work order in `proposals/`.
2. Run `git status` and inspect files you plan to touch; another agent may own uncommitted work. Continue an existing work order instead of starting a parallel one.
3. Before writing any doc, determine its single owner via [docs/guides/development/documentation-workflow.md](docs/guides/development/documentation-workflow.md). Update existing docs; never create ad-hoc status, handover, or notes files.
4. Finish by updating the owner doc (`specs/`, `architecture/`, or `design/` when shipped; `proposals/` status/handover otherwise) and folder `README.md` indexes if a doc was added or moved, then run `npm run docs:check` before committing.

## Workspace & Git Safety

- **Never** `reset`, `stash`, `restore`, or overwrite uncommitted changes belonging to other agents.
- Commit only this task's changes (use a temporary index or hunk staging if a file has mixed edits).
- **Never** push or deploy autonomously. Before pushing shared `main`, inspect `origin/main..HEAD` and confirm each commit with its owner.
- Distinguish read-only lint/typecheck commands from mutating auto-fix commands; never run broad auto-fix globs over files you did not change. See [docs/guides/development/documentation-workflow.md](docs/guides/development/documentation-workflow.md#git--shared-resource-rules).

## Commit messages

- First line: `type(scope): summary`, in English. The scope is optional and lowercase. The summary says what changed and has no final period.
- Types that users notice: `feat`, `fix`, `perf`. Types they do not: `refactor`, `docs`, `test`, `build`, `ci`, `chore`, `style`. Use `revert` to undo a commit.
- For an incompatible change, put `!` before the colon and add a body line `BREAKING CHANGE: effect and what to do`.
- One commit does one thing. The body gives the reason. Never write only `update` or `fix bugs`.
- Write every Markdown file in English, except translations named for their language, text shown to users in their own language, and original names or quotes.

## Quick Verification Commands (Read-Only)

- Before pushing `main` (deploys to production): `npm run preflight` — the CI test job on a clean copy of the commit
- Docs: `npm run docs:check`
- Backend: `cd backend && uv run pytest -q && uv run ruff check gaswise tests ../scripts`
- Frontend: `cd frontend && npm run check:architecture && npm run typecheck && npm run lint && npm test && npm run test:gateway`

## Cross-Agent Skills

Repo-local skills live in `.claude/skills/<skill-name>/SKILL.md` and are symlinked into `.agents/skills/` and `.gemini/skills/` so all agents discover the same skill definitions.
