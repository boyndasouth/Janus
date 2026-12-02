# CLAUDE.md — CurbCut
 
CurbCut is a full-stack multi-agent web accessibility auditor. It:
- audits a live site
- writes source-level fixes
- verifies every fix in a headless browser
- reports honestly on what still needs a human
**Read `SPEC.md` before any task. Build in the milestone order in §13. Follow the rules in §14.**
 
`SPEC.md` is the source of truth for scope, architecture, agents, data model, API, and the build plan.
 
## Current status
- Milestone: **2 — Flow + detection crews — DONE** (DoD met 2026-12-02: `cli scan <url>` runs end-to-end through triage and prints ranked clusters). Branch `milestone-2` merged into `main`, including the pre-Milestone-3 fixes.
- Done (Milestone 1): tools (`ssrf`, hardened `open_page`, `run_axe`, `aria_snapshot`, `keyboard_walk`, `crawl`), fixtures 01–05 + mini-site, `cli raw`, migration + RLS check.
- Done (Milestone 2):
  - CrewAI 1.15.47 Flow (`flows/scan_flow.py`: plan → detect → cluster → triage) with graceful degradation; agents call `RoutedLLM` directly (spike decision, docs/DECISIONS.md).
  - LLM layer (`llm/`): LiteLLM Router with text/vision fallback chains, validate + retry once, token/time budgets, ledger by agent/provider/model, cassettes, `cli llm-check`.
  - Agents (`agents/`): YAML prompts, evidence with stable ids, context validators, deterministic clustering/triage baseline. Vision tools (`tools/vision.py`).
  - Postgres sink (`core/db.py`, asyncpg, statement cache 0); `cli scan` persists when `DATABASE_URL` is set.
  - 21 real cassettes in `evals/cassettes` (secret-scanned) + replay tests.
- Done (pre-Milestone-3 fixes, details in docs/DECISIONS.md):
  - `keyboard_walk` continues past `onfocus="blur()"`: `focus_removed` finding (F55); fixture 06.
  - Deterministic placeholder-only-label check in `aria_snapshot` (SC 3.3.2); fixture 01's seed is found without an LLM.
  - Page loads: `domcontentloaded` + settle (`NAV_SETTLE_MS`), one retry on navigation timeout (`NAV_RETRIES`); a page that can't be loaded is marked `not_audited` with a reason.
  - Daily quotas are tracked per provider until the provider's reset (`LLM_QUOTA_RESET_ZONES`); `provider.exhausted` event; calls continue on live models. The scan stops (exit 3) only when a whole text or vision chain is exhausted.
  - Provider errors are kept in full, redacted and capped (`LLM_ERROR_MAX_CHARS`).
  - W3C BAD home (`--pages 1`, no Gemini): 10 clusters from 38 findings. Before: 1 false keyboard cluster, and axe/images timed out.
- Next: **Milestone 3**: run `scripts/loop_test.py` first (see below), then Fix Author, Verifier (`apply_and_retest`), retry router, Reporter, Honesty Critic.
- Known issues / open questions:
  - Gemini (primary) returned 503 "high demand" all of 2026-12-02, then hit its daily quota. Recent recordings and the W3C run used Groq/OpenRouter, with Gemini removed via env overrides (`LLM_PRIMARY_MODEL`, `LLM_FALLBACK_MODELS`, `LLM_VISION_MODEL`, `LLM_VISION_FALLBACK_MODELS`).
  - Quota exhaustion is in-memory: each CLI run starts clean, so a run can still send one request to a provider that is already exhausted.
  - On W3C BAD, the Screen Reader Simulator's first reply (OpenRouter fallback) had no JSON; the retry, served by Groq, was valid. The vision call fell back from Groq qwen to OpenRouter; LiteLLM doesn't surface the reason.
  - `auditor/69ba8ac610fe74b2.json` is a validation-retry cassette that has been unused since bracketed ids were accepted; it can be pruned.
  - Applying the migration needs a Supabase project; free-tier limits still to be recorded in docs/DECISIONS.md.
  - Dev disk is nearly full (C: ~5 GB free); api image ~6.7 GB. Hash-check site-packages after a rebuild on a tight disk.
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

# 1-token smoke test of every configured model (text + vision); --only filters by name
uv run python -m curbcut.cli llm-check [--only gemini]

# Record / replay LLM cassettes (evals/cassettes); scan cassettes for secrets before committing
#   docker compose run --rm -e LLM_CASSETTE_MODE=record_missing api uv run python -m curbcut.cli scan http://fixtures:8080/04-div-button-images.html --pages 1
docker compose run --rm --no-deps -v "${PWD}/scripts:/scripts:ro" api uv run python /scripts/check_cassettes.py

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
 