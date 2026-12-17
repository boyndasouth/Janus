# CLAUDE.md — Janus
 
Janus is a full-stack multi-agent web accessibility auditor. It:
- audits a live site
- writes source-level fixes
- verifies every fix in a headless browser
- reports honestly on what still needs a human
**Read `SPEC.md` before any task. Build in the milestone order in §13. Follow the rules in §14.**
 
`SPEC.md` is the source of truth for scope, architecture, agents, data model, API, and the build plan.
 
## Current status
- Milestone: **7 — Polish and portfolio package — on branch `milestone-7`, not pushed** (2026-12-07; docs and hygiene only, no product changes, no real LLM requests): MIT `LICENSE`; `.env.example` gains `APP_ENV`, `FIX_LABEL_SOURCE_CHARS`, `WORKER_HEALTH_CHECK_S`; DEPLOY.md VM shape corrected to 1 OCPU / 6 GB; `docs/DECISIONS.md` regrouped into 12 themes + 3 appendices (each theme: decision / alternatives / why / what we'd change; old entries moved intact, line coverage checked); new README (Mermaid architecture, results from `evals/results/latest.json` with caveats, dated real-site snapshots, known limitations); `docs/DEMO.md` (90 s storyboard, W3C BAD); `docs/LAUNCH_CHECKLIST.md` (owner's manual steps). Checks: `check_secrets.py --history` 0 findings, ruff/pyright/pytest (662) pass, smoke evals + gate pass, web lint/typecheck/Vitest (106) pass, live URLs 200. Awaiting the owner's review, push OK and the checklist.
- Post-Milestone-7 SPEC gaps, branch `bot-page` (off `milestone-7`, 2026-12-07): `/bot` page (SPEC §10 user-agent link: what JanusBot does and doesn't do, limits, robots.txt opt-out, contact via GitHub issues) + footer link; axe e2e covers it. The crawler now reads robots.txt before requesting the start page or any redirect target (`safe_get(check_hop=...)`, per-origin cache; DECISIONS.md §6), so a disallowed start page is never loaded; every discovered page is checked against its own host's robots.txt (`CRAWL_MAX_ROBOTS_ORIGINS`, default 5; pages past the cap skipped as `robots_unchecked`). Prod `USER_AGENT` still points at `/how-it-works` until the owner updates the VM's `.env.prod` (LAUNCH_CHECKLIST §4). Merged into `main` (PR #2).
- Edge-case hardening, branch `edge-hardening` (2026-12-07, details in docs/DECISIONS.md §2 "Edge-case hardening"): huge pages (linear `sel()`, `TOOL_TIMEOUT_S` per check → `check_timeout`, `KEYBOARD_WALK_MAX_S` → `ended_by: time_limit`), late-rendering apps (`open_page` waits for fetch/XHR/script traffic, then DOM quiet; `NAV_IDLE_MS`, `NAV_IDLE_QUIET_MS`, `NAV_DOM_QUIET_MS`, `NAV_DOM_QUIET_MAX_MS`; `render_settled`; ~0.28 s per static load), cookie banners (owner's choice "audit, then hide": `tools/consent.py` hides known platforms' banners by CSS for the keyboard walk and screenshots, restores them, Verifier walk too; `PageResult.consent_banner`; checklist item `consent_banner`). Fixture `fixtures/edge/consent-banner.html` (not in expected.yaml). Not exercised on real sites yet (needs real LLM requests). Backend suite now ~450 s (was ~290 s) from the per-load waits.
- Fixtures 09–17, branch `more-fixtures` (2026-12-07, details in docs/DECISIONS.md §9): headings, alt text in context, late render, cookie banner, link purpose, language, autoplay media, data tables, form labels (huge page skipped by the owner). New seed field `review` (axe needs-review). Keyboard walk false positives fixed: Tabs inside one native control (date input, media controls) no longer read as a trap; radios after the first in a group no longer unreachable. Merged (PR #4).
- Recording run for 09–17, branch `record-fixtures-09-17` (2026-12-08, DECISIONS.md §9): ~94 real requests; cassettes for every fixture (138 replayed in a full run); `latest.json` regenerated (recall 1.0, precision 0.949, fixes verified 0.63 / 0.773, false verifies 0, honesty 0, expectation match 0.875); README results updated. Fixed: fixture 10 wrong-alt image past the Vision cap; keyboard stop indexes no longer count Tabs inside a control (gaps read as illogical focus order). Open findings: CSS fixes lose to more specific page rules (f12), heading fix repeated the visible title (f09), aria-label copying bare text beside radios not caught. Pushed.
- Branch `unattempted-kinds` (off `record-fixtures-09-17`, 2026-12-08, DECISIONS.md §9): a merged-in finding with no automatic fix now goes into `human_kinds` when the issue has other targets, so a verified fix settles as needs_human instead of reading verified (fixture 17 `label-title-only`). 2 report cassettes re-recorded; `latest.json`: fixes verified 0.593 / 0.727, expectation match 0.857. Not pushed.
- Branch `per-finding-outcomes` (off `unattempted-kinds`, 2026-12-08, DECISIONS.md §9 "Each finding gets its own outcome"): every finding of an issue gets a `FindingOutcome` (plan time + Verifier), new issue status `partly_fixed` (fix verified, other findings open; joins the combined re-audit; `fix.partly_fixed` event; report/CLI/API/web breakdowns), migration `0003_partly_fixed.sql` (**not applied** to the dev or prod Supabase projects yet), web tolerates unknown statuses (first commit). Eval grades each seed by its own finding: expectation match 0.964 (issue level 0.857, unchanged), 3 partly fixed issues, findings verified 0.634; fix rates unchanged. 11 real requests (reports of 09/13/17). Deploy order: web → `migrate_prod.sh` → `deploy.sh` (LAUNCH_CHECKLIST §4). Not pushed; web UI is the last commit so it can be split into a second PR.
- Branch `nightly-eval` (off `main` after PR #5, 2026-12-08, DECISIONS.md §12): `.github/workflows/nightly-eval.yml` replays the full eval nightly (`run_evals.py --full --mini-site --replay`: models from the committed `latest.json`, `_NoNetwork`, no keys) and `check_eval_gate.py --baseline` requires it to reproduce `latest.json` (timings aside); new gate: a run with 0 model requests fails (a keyless replay without models silently ran with no AI). `est_tokens_per_5_page_scan` / `est_seconds_per_5_page_scan` (5 × median per audited page, labelled an estimate; ~55,700 tokens). Checked locally in a container with no `.env`: gate 0 problems. No real requests. Not pushed.
- Branch `paid-gaps` (off `main` after PR #7, 2026-12-08, DECISIONS.md §9 "Fixtures 18–20"): fixtures 18 (ARIA misuse), 19 (lists, tab order, ids), 20 (frames, landmarks, head) with expectations written before recording; `run_axe` drops axe's `frame-tested` coverage note; `run_evals.py --cost-scan` measures one mini-site scan with a 5-page budget (4 pages audited: 15 requests, 20,887 tokens), also in the nightly. 41 real requests. Eval: expectation match 0.958 (issue level 0.845), fixes verified 0.583 / 0.724, precision 0.95; misses f05, f12, f20 nested-interactive (Fix Author declined). Merged (PR #8; the PR #6 web UI reached `main` via PR #9).
- Branch `landmark-and-decline` (off `main`, 2026-12-08): `duplicate_landmark_unlabeled` covered by axe `landmark-unique` (fixture 20's landmark issue now verified); `nested-interactive` decline retry tried and dropped (the next model declined too: an html edit can't add a sibling). 5 real requests. Fixes verified 0.611 / 0.759, issue-level match 0.859. Merged (PR #10), deployed.
- Branch `f20-expectation` (2026-12-08): owner's decision: `f20-nested-interactive` expects `needs_human` (fix rules can't add a sibling). Grading only; expectation match 0.972, issue level 0.873. Not pushed.
- Branch `better-fix-rules` (off `main`, 2026-12-09, DECISIONS.md §9 "The last two misses"): validator maps a simple selector naming exactly one shown element to its shown selector (f05 `div.content` vs axe's `div`); combined re-audit applies outer fixes first and re-points targets inside a replaced element (`outer_first`); element snapshots list the winning page rule per colour/outline/shadow style when it outranks the element's own selector (`style_rules`, `FIX_MAX_STYLE_RULES`), shown to the Fix Author for CSS issues and accepted by the validator (f12). 8 real requests (fixtures 05, 12), 9 unused cassettes pruned. Eval: expectation match 1.0 (issue level 0.901), fixes verified 0.649 / 0.8 verifiable, findings verified 0.695. Not pushed.
- Branch `rescan-compare` (off `main`, 2026-12-09, PR 1 of 2 for the SPEC §2 stretch "re-scan comparison"; DECISIONS.md §6): migration `0004_findings_rescan.sql` (`findings` table, `scans.rescan_of`, `scans.findings_recorded`; **not applied** to dev or prod Supabase yet: apply before deploying the API); findings persisted per scan; `POST /api/scans {rescan_of, rescan_slug}` (same URL, finished, readable; skips cache, not rate limit; reuses the earlier pages via `revisit_plan`); `GET /api/scans/{id}/compare?with=&with_slug=` (`janus/compare.py`: by page/rule/selector, count fallback, AI/candidate findings in `may_differ`, "no longer detected" wording). No real requests. Merged (PR #14), deployed; 0004 applied on dev and prod.
- Branch `rescan-compare-web` (off `main`, 2026-12-09, PR 2 of 2): "Scan again" on a finished scan (`RescanActions`; the new scan's URL keeps `earlier_slug`), `/scan/[id]/compare` (`CompareLoader`, `CompareView`: as-found scores, no longer detected / new / still detected, may-differ section collapsed, pages not compared), dashboard compare link, "Re-scan: auditing the same N pages…" timeline wording. Vitest 127; e2e `test_rescan_and_compare` (axe in both themes; the rate-limit test now stops at the first 429). No real requests. Merged (PR #15), deployed.
- Branch `readme-agents` (2026-12-09): README gains "The agents" (CrewAI Flow orchestration; 9 agents defined in agents.yaml/tasks.yaml and called through `RoutedLLM`, each with what validates it; the Verifier is code), a re-scan comparison paragraph, a versioned "Tech stack" table (CrewAI 1.15.47 first) split from "Hosting and free tiers". Docs only. Merged (PR #16).
- Branch `ui-inspection` (off `main`, 2026-12-16/17, DESIGN_INSPECTION.md, DECISIONS.md §10 "Inspection Tags"): frontend-only re-skin as the fictional "Janus Office of Web Inspection". It covers: tokens (Archivo + Plex Mono, measured palette, `tests/contrast.test.ts`), stamps and violation tags, the application form (landing), live inspection (5-stop route, inspector's log, office-use panel), correction notices and scorecard, inspector's file with the Certificate of Occupancy always "Withheld — pending human inspection", referrals, the true-copy share page and the case file cabinet (dashboard). All copy is in `lib/copy/inspection.ts`; `tests/honesty-inspection.test.tsx` bans approve/certif/passed-inspection in user-facing strings (3 listed exceptions). No API/Flow/validation/gate changes, no new deps, no real LLM requests. Vitest 301, e2e 23 (axe both themes, reduced motion, more contrast). Also fixed the pre-existing dev "1 Issue": the root layout's theme `<script>` rendered by React on the client (`components/layout/ThemeScript.tsx`). Review screenshots in `docs/screenshots/inspection/` (untracked). Pipeline diagram tidied (`AgentGraph.tsx`, 2026-12-17): equal cards, straight arrows, retry loop below the cards, no scan states on /how-it-works, phone layout no longer drawn off-screen there; Vitest 301, e2e 23 pass. Merged (PR #17, 2026-12-17, CI green on `main`), live on Vercel.
- Branch `docs-after-inspection` (off `main`, 2026-12-17): docs only: DEMO.md storyboard uses the new screen names (share-page fallback starts at 0:45), README, DECISIONS.md §10, DESIGN_INSPECTION.md and LAUNCH_CHECKLIST §2 say the redesign is merged. README screenshot still shows the old design. Not pushed.
- Branch `report-pdf` (off `main`, 2026-12-17, SPEC §2 stretch "PDF export", DECISIONS.md §6 "Report PDF export"): `GET /api/scans/{id}/report.pdf` prints the inspector's file (`janus/report_print.py`, escaped HTML mirroring the web copy deck; withheld certificate, §4, disclaimer; before/after screenshots with alt text) to a tagged PDF with the API's Chromium (`tools/pdf.py`: JS off, offline, every request aborted, `tagged`+`outline`). Owner's conditions: cached per report version at `<scan_id>/report-<digest>.pdf` in the evidence bucket (`PRINT_VERSION` in the digest), one render at a time across API processes (Redis lock, `PDF_LOCK_WAIT_S` → 503 `pdf_busy`; `PDF_RENDER_TIMEOUT_S` → 503 `pdf_failed`), a fresh render counts against the scan rate limit (cache hits free, failures refunded), same access as the report, 409 `report_not_ready`/`report_unavailable`. `tests/test_pdf.py` reads the PDF: structure tree, /MarkInfo, /Lang, title, outline = headings, H1–H3 in reading order, /Alt per screenshot. Web: "Download the file as PDF" (`DownloadPdf.tsx`) + print stylesheet fallback. Measured locally: 1.4–2.8 s, ~224 MB peak. Checks: backend 873 passed / 4 skipped (ruff, pyright clean), Vitest 306, e2e 21 passed + 3 screenshot skips (new `test_report_pdf_download`; axe on every tab incl. the button). No migration, no new dependency, no real LLM requests. Committed (7 commits), not pushed.
- Example scans on prod: 5 (W3C BAD, Deque Mars, UW Accessible University, Deque "Dream Destination", GDS accessibility-tool-audit test cases; the last two run by the owner on 2026-12-08 after deploying PRs #8 and #10).
- Remaining SPEC gaps: demo video (owner, LAUNCH_CHECKLIST §2). Stretch: re-scan comparison and PDF export done; "Fix mode" (GitHub PR, `POST /api/scans/{id}/pr`) not started.
- Milestone 5 (Frontend) DONE, merged into `main` (DoD met 2026-12-03: automated — a fixture scan started from the browser, watched live, fixes/report/needs-a-human tabs, share link opened by a fresh visitor, every page and tab axe-clean in light and dark (`scripts/e2e_web.sh`, 16 tests); manual — GitHub login → dashboard → sign out and Docker hot reload checked by the owner). Screenshots in `docs/screenshots/`.
- Milestone 4 (API + queue + safety) DONE, merged into `main` (DoD 2026-12-02, `scripts/dod_m4.sh`).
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
- Renamed to Janus (2026-12-02): package `janus`, image `janus-api:dev`, user agent `JanusBot`; cassette keys unchanged (details in docs/DECISIONS.md).
- Done (Milestone 4, details in docs/DECISIONS.md):
  - API (`janus/main.py`, `routes/`, `core/repo.py`, `models/api.py`): all SPEC §8 routes except the stretch PR route; `{error: {code, message}}` everywhere (422 included); owner-or-share-slug access (`?slug=` or `X-Share-Slug`), 404 otherwise; `/healthz` with db/redis status; OpenAPI exported to `apps/api/openapi.json` (drift test).
  - Auth (`core/auth.py`, PyJWT): Supabase ES256/RS256 via cached JWKS (the project serves ES256) + legacy HS256 fallback; pinned algorithms; anonymous Supabase sessions get anonymous limits.
  - Safety: SSRF at the API boundary (and again in the worker), pages 5 anon / 15 signed in, 24 h URL cache (own or anonymous scans only, free), Redis sliding-log rate limits 3/h per salted IP hash and 10/h per user (fail closed), queue depth cap, queue position + `estimated_start_seconds`.
  - Worker (`janus/worker.py`, arq 0.28): job id = scan id, `WORKER_MAX_JOBS` 1, timeout = MAX_SCAN_SECONDS + grace, never retried (a crash's second try only marks the scan failed), heartbeat + startup reconciler (stale running → failed, orphaned queued → re-enqueued), daily evidence retention.
  - SSE (`core/sse.py`, `routes/events.py`): `scan_events` tail by id cursor, Last-Event-ID / `since_id`, heartbeats, `end` event on the scan's final status.
  - Failures (`core/failures.py`): `scan.failed` payload `{code, message}` (`url_rejected`, `internal`, `stopped`, `worker_restarted`, `worker_unresponsive`), same message as the row's `error`; exception details in server logs only.
  - Persistence (`core/persist.py`, `scan_runner.py`, migration 0002): pages, clusters, proposals, verifications, report, scores written after every flow step (idempotent upserts) + a final sync; CLI and worker share `run_persisted_scan`.
  - Evidence: private Supabase Storage bucket `evidence`, uploaded per verify round, signed URLs on read, anonymous scans' screenshots purged after 7 days.
  - Supabase: session pooler (limit 15 clients: api 4 + worker 3 in compose), migrations 0001+0002 applied via `migrate`. Upstash only when deployed (`ARQ_POLL_DELAY_S=15` ≈ 177K of 500K commands/month idle); local Redis in compose.
  - Real-LLM end-to-end via the API (fixture 01, `LLM_NUM_RETRIES=0`): completed in 51 s, 7 requests (all Gemini Flash-Lite), score 31 → 96, 2 verified + 1 needs human, AI report, 0 banned phrases. Smoke evals unchanged (0.625 / 0.833, false_verify 0.0).
- Done (Milestone 5, details in docs/DECISIONS.md):
  - Public failure text: every event and share-readable field carries `{code, message}` from `core/failures.py` (`describe_tool_error`, `describe_llm_error`), never exception text; `EVENT_TYPES` registry; `tests/test_event_leaks.py` (13 scenarios, every event type covered).
  - Typed event payloads (`models/events.py`, strict in tests) exported to OpenAPI as a union discriminated by `type`; `cli scan --example` + `scripts/seed_examples.sh` (fixtures 01/03/04, replayed).
  - `apps/web`: Next.js 16 + TS 5.9 + Tailwind 4 in the compose `web` service (node:24-alpine, node_modules/.next in volumes, webpack + polling hot reload; Turbopack does not see bind-mount changes). Only `NEXT_PUBLIC_*` + `API_INTERNAL_URL` reach the container; `lib/env-guard.ts` refuses secret keys.
  - Data: generated `lib/api.ts` (drift test) + openapi-fetch; `ApiError` with code/Retry-After; browser calls refresh a rejected token once, then go anonymous; server calls via `API_INTERNAL_URL`. POST /api/scans always from the browser (per-IP rate limit).
  - Auth: Supabase GitHub OAuth (`@supabase/ssr`): PKCE callback with same-origin `next`, POST sign-out, `proxy.ts` session refresh, `getClaims()` on the server; redirects use the request Host.
  - Pages: landing (form, examples, Audit → Fix → Prove, honest limits), `/scan/[id]` (SSE hook with dedupe/resume, pure reducer, React Flow graph with an aria-hidden non-focusable canvas + hidden text list, step-grouped timeline, score card, batched polite live region, queue banner), result tabs (issues, side-by-side diffs with verdicts/checks/evidence, report, needs a human), `/r/[slug]`, `/dashboard`, `/how-it-works` (eval table from `evals/results/latest.json`).
  - Tests: Vitest 100 (reducer, wording for every event type, announcer, SSE hook, form errors, diff/tabs, env guard, banned phrases in all UI copy); Python e2e 16 (`apps/api/tests_e2e`, axe on every page and tab in both themes, graph read once, keyboard, share link, rate-limit alert, reduced motion).
- Milestone 6 (evals, observability, deploy) **deployed and merged into `main`** (the owner's phone walkthrough is still on `docs/LAUNCH_CHECKLIST.md`) (details in docs/DECISIONS.md, steps in docs/DEPLOY.md):
  - Hosting: Oracle Always Free A1 VM (1 OCPU / 6 GB, arm64; PAYG account with a $1 budget alert and a compartment quota) running `compose.prod.yml` (Caddy HTTPS, api, worker, Redis in a container) at `https://janus-protom.duckdns.org`; frontend on Vercel (`https://janus-liard.vercel.app`, root `apps/web`); separate Supabase prod project. `scripts/vm_bootstrap.sh`, `scripts/deploy.sh [ref]`, `scripts/migrate_prod.sh`, `scripts/prod_smoke.sh <host> <web-origin>` (free checks: healthz, SSRF 422s, CORS, errors; all pass). `APP_ENV=production` guard refuses unsafe settings; `TRUSTED_PROXY_HOPS=1` behind Caddy.
  - CI (`.github/workflows/ci.yml`): secrets scan, backend (ruff, pyright, pytest with Postgres/Redis, cassette scan, smoke evals + `check_eval_gate.py`), web (lint, typecheck, tests). `keepalive.yml` pings `/healthz` daily (needs the `JANUS_HOST` repo variable).
  - Langfuse over OTLP (`core/tracing.py`): private TracerProvider, attribute allowlist, no page content, prompts or URLs; optional (off without keys).
  - Evals: detection precision, `incidental` seeds, median page time, `--mini-site`, fixture 08 (labels that repeat visible text, new `label:duplicate-text` check); per-draft Fix Author validation. Full replay run in `evals/results/latest.json` (recall 1.0, precision 0.923, fix verified 0.688 / 0.846 verifiable, false-verify 0, honesty 0), shown on /how-it-works.
  - Example scans on prod (W3C BAD, Deque Mars, UW Accessible University; robots.txt checked): 59 real LLM requests, no quota errors; worker peaked at 1.31 GiB (idle 0.4 GiB).
- Idle-reclaim protection (2026-12-07): hourly low-priority CPU burst on the VM (`scripts/vm_keepalive_load.sh`, installed by `scripts/vm_install_keepalive.sh [--remove]` and `vm_bootstrap.sh`; DEPLOY.md §9). A mitigation, not a guarantee; this reversed the earlier "no fake load" stance (DECISIONS.md).
- Pre-Milestone-7 polish (2026-12-07, branch `milestone-6-polish`, details in docs/DECISIONS.md):
  - Fix Author: a complete JSON object followed by stray characters is parsed and the tail ignored (`llm.json_tail_ignored`); every other JSON error still fails. Issues declined on their first try whose kinds are in `fixability.RETRY_ON_DECLINE` get one budgeted call on the next live model (`skip_primary`, `fix.retry {reason: declined}`).
  - Validator: aria-label that copies the visible text beside a form control is rejected (use `<label for>`; WCAG 2.5.3).
  - Evals: `fix.same_as` grades a duplicate seed by the seed it duplicates when the Triage Lead merged them; `expectation_match_without_same_as` keeps the old grading; `decline_retries` per kind.
  - Full replay: recall 1.0, precision 0.923, fixes verified 0.688 / 0.846, false verifies 0, honesty 0, expectation match 0.966 (0.897 without `same_as`). Re-recording cost 13 requests; the one Deque diagnosis run cost 22.
  - Supabase usage snapshot in DEPLOY.md §8.
- Next: owner checks the signed-in dashboard on the live site and retakes the README screenshot; owner review of `milestone-7`, then `docs/LAUNCH_CHECKLIST.md` (push, CI, screenshots/video, `JANUS_HOST`, go public); confirm the keepalive timer's CPU spikes in the OCI console.
- Known issues / open questions:
  - Flash-Lite as Fix Author: real-site results swing between runs (Deque Mars: 0 verified in the prod example, 3 in a local re-run). Broad clusters still fail all-or-nothing verification (a fix that clears 14 of 15 elements but adds one new violation is rejected, as it should be), and contrast/CSS drafts fail validation more often. Declines of fixable kinds now get one call on the next model, but no eval run has exercised it yet (`decline_retries` is empty), so whether it helps is unproven (`region` was dropped from the set: its only fixture never verifies). As Honesty Critic it is lenient: an early fixture 01 draft said "applied fixes for 4 issues" (3 were attempted) and passed. Code checks catch wording and numbers, not semantics.
  - The gate skips id-style `#selectors` and URLs inside text; class selectors (`.ada-compliant`) in prose are still scanned.
  - The request budget counts logical calls (including validation retries) but not LiteLLM's internal HTTP retries; real runs use `LLM_NUM_RETRIES=0`.
  - Dev examples (`seed_examples.sh`) are fixtures 01/03/04 only. Fixture 05's `<main>` landmark issue (`landmark-one-main`, axe points at `<html>`) still needs a human by design.
  - The signed-in dashboard is not covered by automated tests (a Supabase session cannot be minted safely in tests); it was checked by hand for Milestone 5.
  - Hot reload in Docker uses webpack polling (~2–4 s); Turbopack does not reload through the Windows bind mount. ESLint is pinned to 9 (deprecated upstream) and TypeScript to 5.9 until `eslint-config-next`/`openapi-typescript` support newer.
  - `scripts/e2e_web.sh` and `scripts/seed_examples.sh` write to the Supabase project in `.env` (like `dod_m4.sh`).
  - Quota exhaustion is in-memory: each CLI run starts clean, so a run can still send one request to a provider that is already exhausted.
  - Free-tier limits and the idle-reclaim risk of the Oracle VM are in docs/DECISIONS.md (sections 7–8, Appendix B) and docs/DEPLOY.md. Supabase usage: dated snapshot in DEPLOY.md §8 (limits not recorded).
  - test-db outlives a test run: API/worker tests use unique URLs and the worker e2e test fails other tests' leftover queued/running rows first. `docker compose --profile db down` resets it.
  - Dev disk is nearly full (C: ~3 GB free); api image ~6.7 GB. Hash-check site-packages after a rebuild on a tight disk.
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
docker compose up --build                    # web :3000, api :8000 (/healthz), worker, redis :6379, fixtures :8080, mini-site :8081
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
uv run arq janus.worker.WorkerSettings       # worker (compose service `worker`)
uv run python -m janus.openapi openapi.json  # re-export the OpenAPI schema after API changes (drift test)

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

# DB + Redis tests (real migrations on tmpfs; Redis db 15 is flushed per test)
docker compose --profile db up -d test-db && docker compose up -d redis
docker compose run --rm -e TEST_DATABASE_URL=postgresql://postgres@test-db:5432/postgres -e TEST_REDIS_URL=redis://redis:6379/15 api uv run pytest
docker compose --profile db down

# Apply supabase/migrations to the Supabase project in .env (each file once)
docker compose --profile tools run --rm migrate

# Milestone 4 DoD: create a scan with curl, stream SSE, hit the anonymous rate limit (replayed LLM, no quota)
bash scripts/dod_m4.sh

# Validate migrations + RLS against a throwaway Postgres
docker compose --profile tools run --rm migrations-check
 
# Frontend (apps/web) — runs in the compose `web` service (http://localhost:3000)
bash scripts/check_disk.sh                   # free space on C: (host); run before npm ci / docker build
docker compose run --rm --no-deps web npm ci # once, and after package.json changes (node_modules volume)
docker compose up -d web                     # dev server, webpack + polling hot reload
docker compose exec web npm run lint         # also: npm run typecheck, npm test (Vitest)
docker compose exec web npm run gen:api      # regenerate lib/api.ts from apps/api/openapi.json (drift test)
#   host alternative: cd apps/web && npm ci && API_INTERNAL_URL=http://localhost:8000 npm run dev

# Web e2e + axe (Python Playwright in the api image; replayed LLM, scan cache off, 24 tests; needs host port 3000 free)
bash scripts/e2e_web.sh [pytest args]

# Dev example scans for the landing page (fixtures 01/03/04, replayed LLM)
bash scripts/seed_examples.sh

# Production (docs/DEPLOY.md): on the VM `bash scripts/deploy.sh [git-ref]`; from this PC:
bash scripts/migrate_prod.sh                  # migrations to the prod Supabase project (.env.prod, ref guards)
bash scripts/prod_smoke.sh <api-host> <web-origin> [--rate-limit]   # free checks; --rate-limit uses ~20 LLM requests
python scripts/check_secrets.py [--history|--self-test]            # tracked files (CI) / every commit
sudo bash scripts/vm_install_keepalive.sh [--remove]                     # on the VM: hourly idle-reclaim CPU burst (DEPLOY.md §9)
docker compose -f compose.prod.yml --env-file .env.prod run --rm worker python -m janus.cli scan <url> --pages 3 --example   # prod example scan, on the VM
 
# Evals (in the container; results in evals/results/latest.json)
uv run python /evals/run_evals.py --smoke --out /tmp/smoke.json   # fixtures 01/03/04 from cassettes, no LLM cost; without --out it overwrites latest.json
uv run python /evals/run_evals.py --full      # every fixture, real LLM calls (run sparingly); --mini-site for the mini-site
#   free full replay of recorded fixtures: -e LLM_CASSETTE_MODE=replay ... --full --pages <recorded pages>
uv run python /evals/run_evals.py --full --mini-site --cost-scan --replay --out /tmp/full.json   # nightly: models from the committed run, no keys
python3 /scripts/check_eval_gate.py --baseline /evals/results/latest.json /tmp/full.json   # must reproduce latest.json (mount -v ./scripts:/scripts:ro)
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
 