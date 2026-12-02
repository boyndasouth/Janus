# CLAUDE.md — CurbCut
 
CurbCut is a full-stack multi-agent web accessibility auditor. It:
- audits a live site
- writes source-level fixes
- verifies every fix in a headless browser
- reports honestly on what still needs a human
**Read `SPEC.md` before any task. Build in the milestone order in §13. Follow the rules in §14.**
 
`SPEC.md` is the source of truth for scope, architecture, agents, data model, API, and the build plan.
 
## Current status
<!-- Update this section at the end of every session -->
- Milestone: **1 — Skeleton + tools — DONE** (DoD met 2026-12-01: pytest green, `cli raw` prints axe/keyboard/aria findings)
- Done:
  - Monorepo scaffold, Docker image (Playwright 1.65.2 noble + uv 0.11.33), compose (`api`, `fixtures`, `migrations-check`)
  - Tools with tests: `ssrf.validate_url` + `safe_get`, hardened `open_page` (SSRF route guard incl. redirect hops), `run_axe` (axe-core 4.14.1 vendored), `aria_snapshot`, `keyboard_walk`, `crawl` (+ RFC 9309 robots, sitemap, links)
  - Fixtures 01–05 + `fixtures/site/` mini-site + `fixtures/expected.yaml`
  - `emit_event` interface (stderr sink in CLI), `supabase/migrations/0001_init.sql` + RLS check
- In progress: **Milestone 2** (branch `milestone-2`): Flow + detection crews, `cli scan`.
  - Commit 1 done: `crewai[litellm]==1.15.47` (litellm 1.105.3), `asyncpg`; spike findings in docs/DECISIONS.md.
  - Commit 2 done: vision tools (`list_images`, `screenshot_element`, `capture_images`) + shared `dom_js.SELECTOR_JS`.
  - Commit 3 done: `curbcut/llm/` — router (text/vision fallback chains), `RoutedLLM` (validate + retry once), `TokenLedger` (per agent/provider/model, budgets), cassettes (off/replay/record/record_missing).
  - Commit 4 done: evidence (`models/evidence.py`, `agents/evidence.py`), agent output models with context validators (`models/agents.py`), clustering/triage + deterministic baseline (`agents/clustering.py`).
  - Commit 7 done: Postgres sink (`core/db.py`: asyncpg pool, statement cache 0, `create_scan`/`finish_scan`, `PostgresEventSink`); `cli scan` persists when `DATABASE_URL` is set; compose `test-db` (profile db).
  - Commit 6 done: `ScanFlow` (plan → detect → cluster → triage, degradation, events), `flows/run.py` `run_scan`, `cli scan`, compose `fixtures-site` (:8081).
  - Commit 5 done: agent prompts (`agents/agents.yaml`, `tasks.yaml`) + runners (`agents/crews.py`: plan_crawl, review_keyboard, review_screen_reader, inspect_images, audit, triage).
  - Decision: agents call `RoutedLLM` directly (CrewAI's agent loop uses sync `call()` in threads); CrewAI Flow orchestrates.
  - Next: commit 8 — real recording run on fixtures (cassettes), fallback proof, unrecorded W3C BAD run; then mark Milestone 2 DONE.
- Blockers / open questions:
  - Keys available: Gemini (primary), Groq + OpenRouter (fallbacks; Cerebras dropped). Applying the migration needs a Supabase project.
  - Dev disk is nearly full (C: ~2 GB free); the api image is ~6.7 GB. Hash-check site-packages after a rebuild on a tight disk.
  - Free-tier limits still to be recorded in docs/DECISIONS.md at account setup.
## Stack (summary — details in SPEC.md §5)
- **Frontend:** `apps/web`
  - Next.js (App Router), TypeScript, Tailwind, shadcn/ui
  - Deployed on Vercel
- **Backend:** `apps/api`
  - Python 3.12, FastAPI, Pydantic v2
  - Dependencies managed with `uv`
  - arq worker on Upstash Redis
- **Agents:**
  - CrewAI Flows + Crews
  - LiteLLM router (Gemini primary; Groq/OpenRouter fallback)
- **Browser:** Playwright (Chromium), axe-core injected from the vendored `axe.min.js`
- **Data/Auth:** Supabase (Postgres + GitHub OAuth). Migrations live in `supabase/migrations/`.
- **Observability:** Langfuse via OpenTelemetry
## Commands
```bash
# Full local stack (preferred — dev machine is Windows)
docker compose up --build                    # api on :8000 (/healthz), fixtures on :8080, mini-site on :8081
docker compose build api                     # rebuild after changing pyproject.toml/uv.lock

# Backend — run inside the container: docker compose run --rm api <command>
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run pyright
uv run python -m curbcut.cli raw <url>       # deterministic tools on one page (Milestone 1)
#   e.g. docker compose run --rm api uv run python -m curbcut.cli raw http://fixtures:8080/03-focus-trap-modal.html
uv run python -m curbcut.cli scan <url> [--pages N] [--no-llm] [--json]   # ScanFlow through triage (Milestone 2)
#   e.g. docker compose run --rm api uv run python -m curbcut.cli scan http://fixtures-site:8081/index.html --pages 2
uv run arq curbcut.worker.WorkerSettings     # worker (Milestone 4)

# Dependencies: lock inside a container (host uv hits TLS resets on this machine)
docker run --rm -v "${PWD}/apps/api:/app" -w /app ghcr.io/astral-sh/uv:0.11.33-python3.12-trixie-slim uv lock

# CrewAI/LiteLLM API spike (offline, no keys)
docker compose run --rm --no-deps -v "${PWD}/scripts:/scripts:ro" api uv run python /scripts/crewai_spike.py

# Vendored axe-core (re-run to upgrade; sha512-verified against npm)
python scripts/vendor_axe.py [VERSION]

# DB tests (scans + scan_events against the real migrations; data on tmpfs)
docker compose --profile db up -d test-db
docker compose run --rm -e TEST_DATABASE_URL=postgresql://postgres@test-db:5432/postgres api uv run pytest -m db
docker compose --profile db down

# Validate migrations + RLS against a throwaway Postgres
docker compose --profile tools run --rm migrations-check
 
# Frontend (inside apps/web)
npm install
npm run dev
npm run lint && npm run typecheck && npm test
npm run gen:api        # regenerate TS types from the FastAPI OpenAPI schema
 
# Evals
uv run python evals/run_evals.py --smoke     # cassettes, no LLM cost
uv run python evals/run_evals.py --full      # real LLM calls, run sparingly
```
If a command above doesn't exist yet, create it as part of the current milestone. Keep this list accurate.
 
## Working rules
These rules expand on SPEC.md §14. If they ever conflict, SPEC.md §14 wins.
 
1. **Follow the milestone order** in SPEC.md §13. Don't start the frontend until the CLI scan works end-to-end.
2. **Tools before agents.** Every tool in `curbcut/tools/` is a plain, typed, tested Python function before it gets wrapped for CrewAI.
3. **Detection and verification are deterministic** (axe, keyboard walk, aria snapshot, contrast math). LLMs make judgments, cluster findings, write fixes, and write the report. LLMs never compute metrics or invent WCAG criteria.
4. **Every agent output is a Pydantic model** from `curbcut/models/`. If parsing fails, retry once with the validation error included, then fail gracefully.
5. **No hardcoded model names, keys, limits, or URLs.** Everything goes through `curbcut/core/config.py`, read from env vars. Keep `.env.example` updated. Never commit `.env`.
6. **Ask before adding any dependency** not listed in SPEC.md §5. Log approved additions in `docs/DECISIONS.md`.
7. **Tests with every change.**
   - Unit tests never call real LLMs; use recorded cassettes.
   - Tool tests run against `fixtures/`.
8. **Every scan must respect the safety rules in SPEC.md §10:**
   - SSRF validation, including after redirects
   - page limits, rate limits, and budgets
9. **Honesty rule.** Product copy, reports, and UI must never say "compliant," "fully accessible," or "ADA certified." Every report includes what automated testing can't verify.
10. **The app must pass its own audit.** Use semantic HTML, keyboard support, visible focus, and `prefers-reduced-motion`.
11. **Windows dev machine.**
    - Everything must run via Docker Compose.
    - Avoid native compiled dependencies outside containers.
    - Use forward slashes and `pathlib` in Python paths.
## Code conventions
- **Python:**
  - Type hints everywhere; async for I/O (FastAPI routes, Playwright, DB).
  - `ruff` handles lint and format.
  - Modules stay small and single-purpose.
- **Errors:** API errors use the shape `{error: {code, message}}`. Never leak stack traces to clients.
- **Events:** any agent or tool step that a user would care about calls `emit_event(scan_id, type, agent, payload)`. The live UI depends on this.
- **TypeScript:**
  - Strict mode.
  - API types come only from the generated `lib/api.ts`; never hand-write them.
  - Server components by default.
- **Commits:** small and focused, using conventional prefixes (`feat:`, `fix:`, `test:`, `docs:`, `chore:`).
## Before milestone 3 (remediation loop)
Run `scripts/loop_test.py` (the toy CrewAI Flow with a router loop back to an earlier step, no LLM).
- If it loops correctly, use the router-loop design from SPEC.md §6.
- Otherwise, implement the retry loop inside a single `remediate` step.
Record the CrewAI version and the decision in `docs/DECISIONS.md`.
 
## When library docs disagree with SPEC.md
Follow the current library docs (CrewAI, Playwright, LiteLLM, Supabase). Note the deviation in `docs/DECISIONS.md`. Don't silently invent APIs; check the installed version.
 
## End of every task
- Summarize what changed and how to test it, in 3–6 lines.
- Update **Current status** above.
- Make sure lint, typecheck, and tests pass.
 