---
name: gaswise-docs
description: Follow GasWise single-owner documentation routing, proposal lifecycle, multi-agent handover, and docs:check verification. Use before creating or updating any markdown file in docs/, AGENTS.md, or CLAUDE.md.
---

# GasWise Documentation & Handover Workflow

1. Read `docs/README.md` to locate the domain and existing owner docs.
2. Route facts by kind via `docs/guides/development/documentation-workflow.md`:
   - Shipped product behavior → `docs/specs/`
   - Code structure, module boundaries, data flow → `docs/architecture/`
   - UI tokens, components, visual patterns → `docs/design/`
   - Runbooks, dev/ops procedures → `docs/guides/`
   - Active multi-step work & handover state → `docs/proposals/<topic>/`
   - Hard-to-reverse cross-module decisions → `docs/adr/`
3. Keep every new doc under its folder line budget, start with `# Title` and `> Status: <current | active work>. Last updated: YYYY-MM-DD.`, and add it to its folder `README.md` index in the same change.
4. Run `npm run docs:check` before committing.
