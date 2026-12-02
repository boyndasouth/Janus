# CLAUDE.md — Janus
 
Janus is a full-stack multi-agent web accessibility auditor. It:
- audits a live site
- writes source-level fixes
- verifies every fix in a headless browser
- reports honestly on what still needs a human
**Read `SPEC.md` before any task. Build in the milestone order in §13. Follow the rules in §14.**
 
`SPEC.md` is the source of truth for scope, architecture, agents, data model, API, and the build plan.
 
## Current status
- Milestone: **3 — Remediation loop + reporting — DONE** (DoD met 2026-12-02: fixture 01 scan → 3 fixes verified in a browser with before/after counts, score 31 → 96, AI report with 0 banned phrases). Branch `milestone-3` merged into `main`.
- Done (Milestones 1–2 + pre-Milestone-3 fixes): tools, fixtures 01–06 + mini-site, `cli raw`, migration + RLS check; CrewAI 1.15.47 ScanFlow through triage, LiteLLM layer (fallback chains, budgets, ledger, per-provider daily quotas, cassettes, `cli llm-check`), YAML agents with context validators, Postgres event sink. Details in docs/DECISIONS.md.
- Done (Milestone 3, details in docs/DECISIONS.md):
  - Retry design: router loop (`scripts/loop_test.py`, crewai 1.15.47). Flow: `triage → prepare_fixes → author_fixes ⇄ verify_fixes → final_audit → write_report → honesty_check`.
  - Fix Author (`agents/fix_author.py`, `fix_rules.py`, `fixability.py`): code routes unfixable issues without an AI call; validators enforce shown selectors only, one element per html edit (wrapping labels), no hiding, native over ARIA, minimal diffs, Vision-only alt text, safe output. `tools/dom.py: element_snapshots`.
  - Verifier (`tools/verify.py: apply_and_retest`): fresh guarded loads, DOM-identity matching, per-kind re-checks (axe / keyboard walk / aria / placeholder), new-violation and moved-problem rejection, needs_human for undetermined checks, alt text and judgments; before/after screenshots in `EVIDENCE_DIR`. Combined re-audit of all verified fixes (`reaudit_page`) gives `score_after` and catches false verifies.
  - Reporting (`agents/report.py`, `core/honesty.py`, `agents/scoring.py`, `agents/manual_checklist.yaml`): code-built Report, AI claims validated for refs, numbers and banned phrases; Honesty Critic (1 review + 1 revision); gate over all prose, AI text withheld if it fails; template report always available. Identifiers are not claims: URLs and `#selectors` inside text, and URL/selector/id/path fields, are skipped by the gate (e.g. `https://example.com/ada-compliant-guide`).
  - Budgets: `MAX_LLM_REQUESTS_PER_SCAN` (40), fix-round/report time reserves; budget stops give `partial` with a report.
  - CLI: per-fix diffs, verification, score before → after, report summary; `--no-fix`.
  - Evals: `janus/evaluation.py`, `evals/run_evals.py` (`--smoke` from cassettes), fix expectations in `fixtures/expected.yaml`, fixture 07 (fix traps). 57 cassettes (secret-scanned).
  - Metrics (smoke): fix_verified_rate 0.625 over all attempts, 0.833 over verifiable attempts (target 0.70 applies here; alt-text and judgment issues excluded because they always need a human), false_verify_rate 0.0, honesty_violations 0, expectation_match 1.0.
- Renamed CurbCut → Janus (2026-12-02): package `janus`, image `janus-api:dev`, user agent `JanusBot`; cassette keys unchanged (details in docs/DECISIONS.md).
- Next: **Milestone 4** (API + queue + safety, SPEC §13 Day 4). Also carry over: persist clusters, proposals, verifications, the report and scores to Postgres (tables exist; deferred from Milestone 3), upload evidence screenshots to Supabase Storage.
- Known issues / open questions:
  - Flash-Lite as Fix Author sometimes declines fixable work (W3C BAD: removing 14 `onfocus="blur()"` handlers, which fixture 06 shows it can do). As Honesty Critic it is lenient: an early fixture 01 draft said "applied fixes for 4 issues" (3 were attempted) and passed. Code checks catch wording and numbers, not semantics.
  - The gate skips id-style `#selectors` and URLs inside text; class selectors (`.ada-compliant`) in prose are still scanned.
  - The request budget counts logical calls (including validation retries) but not LiteLLM's internal HTTP retries; real runs use `LLM_NUM_RETRIES=0`.
  - Fixture 05 has fix expectations but no recorded cassettes.
  - Quota exhaustion is in-memory: each CLI run starts clean, so a run can still send one request to a provider that is already exhausted.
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
uv run python -m janus.cli raw <url>         # deterministic tools on one page (Milestone 1)
#   e.g. docker compose run --rm api uv run python -m janus.cli raw http://fixtures:8080/03-focus-trap-modal.html
uv run python -m janus.cli scan <url> [--pages N] [--no-llm] [--no-fix] [--json]   # audit, fix, verify, report
#   e.g. docker compose run --rm api uv run python -m janus.cli scan http://fixtures:8080/01-form-labels.html --pages 1
#   real runs: add -e LLM_NUM_RETRIES=0 -e LLM_RATE_LIMIT_RETRIES=1 (the request budget can't see HTTP retries)
uv run arq janus.worker.WorkerSettings       # worker (Milestone 4)

# Dependencies: lock inside a container (host uv hits TLS resets on this machine)
docker run --rm -v "${PWD}/apps/api:/app" -w /app ghcr.io/astral-sh/uv:0.11.33-python3.12-trixie-slim uv lock

# 1-token smoke test of every configured model (text + vision); --only filters by name
uv run python -m janus.cli llm-check [--only gemini]

# Record / replay LLM cassettes (evals/cassettes); scan cassettes for secrets before committing
#   docker compose run --rm -e LLM_CASSETTE_MODE=record_missing api uv run python -m janus.cli scan http://fixtures:8080/04-div-button-images.html --pages 1
docker compose run --rm --no-deps -v "${PWD}/scripts:/scripts:ro" api uv run python /scripts/check_cassettes.py

# CrewAI/LiteLLM API spike (offline, no keys)
docker compose run --rm --no-deps -v "${PWD}/scripts:/scripts:ro" api uv run python /scripts/crewai_spike.py

# Router-loop check for the remediation retry design (offline, no keys)
docker compose run --rm --no-deps -v "${PWD}/scripts:/scripts:ro" api uv run python /scripts/loop_test.py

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
 
# Evals (in the container; results in evals/results/latest.json)
uv run python /evals/run_evals.py --smoke     # fixtures 01/03/04 from cassettes, no LLM cost
uv run python /evals/run_evals.py --full      # every fixture, real LLM calls (run sparingly)
#   free full replay of recorded fixtures: -e LLM_CASSETTE_MODE=replay ... --full --pages <recorded pages>
```
If a command above doesn't exist yet, create it as part of the current milestone. Keep this list accurate.
 
## Working rules
These rules expand on SPEC.md §14. If they ever conflict, SPEC.md §14 wins.
 
1. **Follow the milestone order** in SPEC.md §13. Don't start the frontend until the CLI scan works end-to-end.
2. **Tools before agents.** Every tool in `janus/tools/` is a plain, typed, tested Python function before it gets wrapped for CrewAI.
3. **Detection and verification are deterministic** (axe, keyboard walk, aria snapshot, contrast math). LLMs make judgments, cluster findings, write fixes, and write the report. LLMs never compute metrics or invent WCAG criteria.
4. **Every agent output is a Pydantic model** from `janus/models/`. If parsing fails, retry once with the validation error included, then fail gracefully.
5. **No hardcoded model names, keys, limits, or URLs.** Everything goes through `janus/core/config.py`, read from env vars. Keep `.env.example` updated. Never commit `.env`.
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
 