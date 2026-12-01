# CurbCut — Product & Technical Spec

> An accessibility remediation crew: a multi-agent system that audits a live website, writes code fixes, **proves each fix works by re-testing it in a real browser**, and reports honestly on what still needs a human.

**Owner:** Shiwin
**Timeline:** 7 days
**Budget:** $0 (free tiers only)
**Status:** Ready to build

---

## 0. How to use this file

- **Claude Code:** put this file at the repo root as `SPEC.md`. Create a `CLAUDE.md` containing: `Read SPEC.md before any task. Build in the milestone order in §13. Follow the rules in §14.`
- **Claude Projects:** upload this file to the project knowledge. Start each chat with "Working on milestone N from SPEC.md."
- This spec is the source of truth. If an implementation detail conflicts with the current docs for a library (CrewAI, Playwright, LiteLLM), **follow the current docs** and note the deviation in `docs/DECISIONS.md`.

---

## 1. Problem & positioning

**Problem**
- The WebAIM Million 2026 report found detectable WCAG 2 A/AA failures on 95.9% of the top 1M home pages, averaging 56.1 errors per page. That is up from 94.8% and 51 errors in 2025.
- DOJ's ADA Title II rule requires WCAG 2.1 AA for state and local government web content.
  - Deadline for entities with population ≥50k: April 26, 2027.
  - Deadline for smaller entities: April 26, 2028.

**The market gap:** "AI accessibility" products are mostly overlays (JS widgets). In January 2025, the FTC fined accessiBe $1M for falsely claiming its AI widget made websites WCAG compliant.

**CurbCut's positioning is the opposite of an overlay:**
1. **Fix at the source.** Generate real HTML/CSS/ARIA patches, not runtime widgets.
2. **Prove it.** Every fix is applied in a headless browser and re-tested. Fixes that don't pass are rejected.
3. **Be honest.** Never claim "compliant." Always list what automated testing *cannot* verify and what needs human review.

**Target users (for the pitch)**
- Small city/county web teams facing the Title II deadline.
- Agencies and freelancers who maintain client sites.
- Developers who want an accessibility pass before launch.

**Portfolio goal:** demonstrate production-grade multi-agent engineering:
- orchestration with typed state
- closed-loop verification
- evals in CI
- observability
- cost controls
- a deployed full-stack app that anyone can try

---

## 2. Scope

### In scope (MVP, days 1–7)
- **Public "Audit mode."**
  - Anyone pastes a URL; no login.
  - CurbCut crawls up to 5 pages, runs the agent crew, and streams progress live.
  - Output: issues grouped by root cause, verified DOM-level fixes with diffs, before/after scores, and a shareable report.
- **Signed-in mode (GitHub login).**
  - Higher limits: 15 pages.
  - Scan history.
  - Sharable report links.
- **Five clickable example sites** on the landing page, with cached results so the demo always works.
- Eval harness plus CI.
- Deployed frontend and backend.

### Stretch (only after MVP is done)
- **"Fix mode":** connect a GitHub repo; CurbCut finds where each fix belongs in the source and opens a PR.
- PDF export of the report.
- Re-scan comparison: diff two scans of the same site over time.

### Non-goals
- Overlays or injected widgets of any kind.
- Claiming legal compliance or producing a legally binding VPAT/ACR.
- Scanning pages behind a login.
- Mobile app accessibility.
- PDF document accessibility.

---

## 3. User stories

1. **Visitor (audit).** As a visitor, I paste `https://example.gov` and within about 3 minutes I watch agents work and see:
   - a score
   - the top issues in plain language
   - before/after code diffs that were verified in a browser
2. **Visitor (example).** As a visitor with no site in mind, I click an example chip and see a full result instantly.
3. **Signed-in user.** As a signed-in user, I can see my past scans and share a public report link with my team.
4. **Recruiter.** As a recruiter, I can open the "How it works" page and see:
   - the agent graph
   - the eval scores
   - the Langfuse trace screenshot that proves the system is instrumented
5. **Stretch.** As a developer, I connect my repo and receive a PR containing the verified fixes.

---

## 4. Architecture

```
┌────────────────────┐   HTTPS/JSON + SSE   ┌──────────────────────────────────┐
│  Next.js (Vercel)  │ ───────────────────▶ │  FastAPI API (Docker container)  │
│  - landing + scan  │ ◀─────────────────── │  - auth check (Supabase JWT)     │
│  - live run view   │   event stream       │  - rate limits (Upstash Redis)   │
│  - report pages    │                      │  - SSRF-safe URL validation      │
└─────────┬──────────┘                      │  - enqueue job                   │
          │ Supabase Auth (GitHub OAuth)    └──────────────┬───────────────────┘
          ▼                                                │ arq job queue (Redis)
┌────────────────────┐                      ┌──────────────▼───────────────────┐
│ Supabase Postgres  │ ◀──── writes ─────── │  Worker (same image)             │
│ scans, pages,      │                      │  CrewAI Flow ─▶ Crews ─▶ Tools   │
│ issues, fixes,     │                      │  Playwright + Chromium + axe-core│
│ events, reports    │                      │  LiteLLM router (Gemini/Groq/…)  │
└────────────────────┘                      │  Langfuse tracing (OTel)         │
                                            └──────────────────────────────────┘
```

**Key design decisions**
- **Event-sourced progress.**
  - The worker appends rows to `scan_events`.
  - The API's SSE endpoint tails that table, polling about once per second with a `since_id` cursor.
  - Why: the API and worker can be separate processes and restarts don't lose progress. The frontend can reconnect with `Last-Event-ID`.
- **Deterministic tools, LLM judgment.**
  - Detection is done by code: axe-core, Playwright keyboard traversal, aria snapshots, contrast math.
  - Agents do the judgment work: clustering, prioritizing, alt-text quality, writing fixes, writing reports.
  - LLMs never compute contrast ratios or invent WCAG criteria.
- **Verification is mandatory.**
  - A fix is `verified` only if re-running the relevant deterministic checks on the patched DOM shows the targeted violations are gone *and* no new violations appeared.
- **API and worker share one Docker image** with two entrypoints. On constrained hosts they can run in one container: API process plus worker process managed by `honcho` or a small shell script.

---

## 5. Tech stack

| Layer | Choice | Notes |
|---|---|---|
| Frontend | Next.js (App Router), TypeScript, Tailwind, shadcn/ui | Deploy on Vercel Hobby |
| Diff/code view | `react-diff-viewer-continued` or Monaco diff | Shows before/after patches |
| Agent graph viz | React Flow (`@xyflow/react`) | Live agent graph on the scan page |
| Backend | Python 3.12, FastAPI, Pydantic v2, `uv` for deps | 3.12 avoids known compiled-dependency issues |
| Orchestration | CrewAI **Flows** + Crews | Typed state, `@router` loops |
| LLM access | LiteLLM router | Primary: Gemini (vision-capable, free tier). Fallbacks: Groq, Cerebras. Model names live in env vars, not hardcoded. |
| Browser | Playwright (Chromium), axe-core | Inject `axe.min.js` (vendored from npm `axe-core`) via `page.add_script_tag`, then run `axe.run()` with `page.evaluate` |
| Queue | `arq` on Upstash Redis | Also used for rate limiting and caching |
| DB/Auth | Supabase (Postgres + Auth with GitHub provider) | API verifies the Supabase JWT |
| Observability | Langfuse Cloud (Hobby) via OpenTelemetry | One trace per scan; spans per agent/task/tool |
| Backend hosting | Hugging Face Spaces (Docker) **or** Koyeb/Render free | Chromium needs about 1GB+ RAM. Check limits at setup. |
| CI | GitHub Actions | Lint, typecheck, unit tests, eval smoke test |
| Local dev | Docker Compose | Services: api, worker, redis, plus Supabase cloud |

> **Setup checklist:** free-tier limits change. On Day 1, confirm current limits for Gemini API, Groq, Supabase, Upstash, Langfuse, and the chosen backend host. Record them in `docs/DECISIONS.md`.

---

## 6. Agent design

Ten agents run in four crews, orchestrated by one Flow. Every agent output is a **Pydantic model**, never free text.

### Crew A — Discovery

**1. Crawl Planner**
- Tools: `fetch_sitemap`, `extract_links`, `robots_check`.
- Given the start URL and page budget, picks pages that maximize **template coverage**. It dedupes by URL pattern and layout so it doesn't audit 5 near-identical blog posts.
- Output: `CrawlPlan{pages: [PageTarget{url, reason, template_guess}]}`.

### Crew B — Detection (runs per page; the three specialists run in parallel)

**2. Auditor**
- Tool: `run_axe(url)` returns raw violations.
- The agent **clusters** violations by root cause across pages. For example, "nav component missing labels on all 5 pages" becomes one cluster.
- Output: `IssueCluster[]` with WCAG success criterion, impact, affected selectors, and page count.

**3. Keyboard Navigator**
- Tool: `keyboard_walk(url, max_tabs=60)`.
  - Presses Tab repeatedly.
  - Records the focused element, its bounding box, whether a focus indicator is visible (screenshot diff of focused vs unfocused), and trap detection (focus cycling inside a region).
- Finds: focus traps, unreachable interactive elements, illogical focus order, invisible focus.

**4. Vision Inspector** (multimodal)
- Tools: `screenshot_element(selector)`, `list_images(url)`.
- Judges:
  - Is each image's alt text **accurate and useful** (not just present)?
  - Is the focus indicator perceivable?
  - Is text placed over images?
- Must cap images reviewed per page (≤10) to control cost.

**5. Screen Reader Simulator**
- Tool: `aria_snapshot(url)` using Playwright's locator `aria_snapshot()`.
- Reviews the accessibility tree like a screen reader user would:
  - heading hierarchy
  - landmark structure
  - link text like "click here"
  - unlabeled buttons
  - ARIA misuse

**6. Triage Lead**
- Merges the outputs of agents 2–5, removes duplicates, and ranks issues by user impact × reach × fix effort.
- Selects the top N clusters (default 8) for remediation, based on budget.
- Output: `TriagedIssue[]`.

### Crew C — Remediation (loop)

**7. Fix Author**
- For each triaged issue, produces `FixProposal{issue_id, target_selector, patch_type: html|css|aria_attr, before_html, after_html, css?, rationale, wcag_sc}`.
- Rules:
  - Prefer native HTML over ARIA.
  - Make minimal diffs.
  - Never add `aria-hidden` to hide problems.
  - Never generate alt text for images it hasn't seen; route those to the Vision Inspector's description.

**8. Verifier** (mostly deterministic, with an LLM only for explanation)
- Tool: `apply_and_retest(url, FixProposal)`. It:
  - loads the page
  - applies the patch to the live DOM (replaces `outerHTML` or injects CSS)
  - re-runs axe scoped to the element plus the checks relevant to the issue type (keyboard walk for focus issues, aria snapshot for naming issues)
- Output: `Verification{status: verified|rejected|needs_human, violations_before, violations_after, new_violations, evidence_screenshot_url}`.
- A rejected fix goes back to the Fix Author along with the failure reason. **Maximum 2 retries**; after that the issue is marked `needs_human`.

### Crew D — Reporting

**9. Compliance Reporter**
- Writes the report:
  - executive summary
  - score
  - issues mapped to WCAG 2.1 AA success criteria
  - verified fixes
  - **"What automated testing cannot tell you"** (a manual-review checklist: captions, cognitive load, meaningful sequence, etc.)
- Output: `Report` (structured), which is rendered to the frontend.

**10. Honesty Critic**
- Reviews the report against rules. Any violation causes a revision (maximum 1 loop).
- Rules:
  - The words "compliant," "fully accessible," and "ADA certified" are **banned**.
  - Every claim must reference a finding ID.
  - Scores must match the data.

### Flow sketch

Pseudocode. Verify the current CrewAI Flow API (`@start`, `@listen`, `@router`, `or_`) against the docs.

```python
class ScanState(BaseModel):
    scan_id: str
    start_url: HttpUrl
    page_budget: int
    crawl_plan: CrawlPlan | None = None
    clusters: list[IssueCluster] = []
    triaged: list[TriagedIssue] = []
    proposals: dict[str, FixProposal] = {}
    verifications: dict[str, Verification] = {}
    attempts: dict[str, int] = {}
    report: Report | None = None
    tokens_used: int = 0

class ScanFlow(Flow[ScanState]):
    @start()
    def plan(self): ...                      # Crew A
    @listen(plan)
    def detect(self): ...                    # Crew B; asyncio.gather per page, specialists in parallel
    @listen(detect)
    def triage(self): ...
    @listen(or_(triage, "retry"))
    def author_fixes(self): ...              # only for issues still pending
    @router(author_fixes)
    def verify(self):                        # deterministic apply_and_retest
        # increment attempts; rejected & attempts<=2 → "retry"
        return "retry" if self._has_retryable() else "report"
    @listen("report")
    def write_report(self): ...              # Crew D incl. critic loop
```

**Budget guards**
- Every step checks `tokens_used` against `MAX_TOKENS_PER_SCAN` and a wall-clock limit (`MAX_SCAN_SECONDS`, default 300).
- When a budget is exceeded, the flow skips to the report with partial results and states this clearly in the report.

**Events:** every agent start/finish, tool call, and verification result calls `emit_event(scan_id, type, agent, payload)`, which writes a `scan_events` row.

---

## 7. Data model (Postgres / Supabase)

```sql
scans(
  id uuid pk, user_id uuid null, start_url text, status text,
  -- status: queued|running|completed|failed|partial
  page_budget int, score_before int, score_after int,
  tokens_used int, cost_estimate_usd numeric, error text,
  is_example bool default false, share_slug text unique,
  created_at timestamptz, finished_at timestamptz
)
pages(id uuid pk, scan_id fk, url text, template_guess text, axe_violation_count int, screenshot_url text)
issue_clusters(
  id uuid pk, scan_id fk, title text, wcag_sc text, impact text,
  source_agent text, page_count int, selectors jsonb, priority int,
  status text  -- open|fixed_verified|needs_human|not_attempted
)
fix_proposals(id uuid pk, cluster_id fk, attempt int, patch_type text, before_html text, after_html text, css text, rationale text)
verifications(id uuid pk, proposal_id fk, status text, violations_before int, violations_after int, new_violations jsonb, evidence_url text)
scan_events(id bigserial pk, scan_id fk, ts timestamptz, type text, agent text, payload jsonb)
reports(scan_id pk fk, body jsonb, critic_passes int)
```

- **RLS (row-level security):** a scan is readable by its owner or via `share_slug`. Anonymous scans are readable only via `share_slug`.
- **Storage:** screenshots go to Supabase Storage. Delete anonymous-scan screenshots after 7 days.

---

## 8. API (FastAPI)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/scans` | optional | Body `{url}`. Validates the URL (§10), checks rate limit and cache, enqueues the job, returns `{scan_id, share_slug}` |
| GET | `/api/scans/{id}` | owner/slug | Scan summary plus status |
| GET | `/api/scans/{id}/events` | owner/slug | **SSE** stream; supports `Last-Event-ID` |
| GET | `/api/scans/{id}/issues` | owner/slug | Clusters with proposals and verifications |
| GET | `/api/scans/{id}/report` | owner/slug | Report JSON |
| GET | `/api/r/{share_slug}` | public | Resolves a share link |
| GET | `/api/me/scans` | required | The user's scan history |
| GET | `/api/examples` | public | Cached example scans |
| GET | `/api/queue` | public | Queue depth for the "you're #N in line" UI |
| GET | `/healthz` | public | Liveness, plus Redis/DB checks |
| POST | `/api/scans/{id}/pr` | required | **Stretch:** open a GitHub PR |

Errors use a consistent shape: `{error: {code, message}}`. All responses use typed Pydantic schemas, and the OpenAPI spec is exported to the frontend via `openapi-typescript`.

---

## 9. Frontend (Next.js)

**`/` — landing**
- URL input plus "Scan."
- Five example chips.
- A three-step explainer: Audit → Fix → Prove.
- An honest disclaimer line.

**`/scan/[id]` — live run view, the centerpiece**
- **Left:** a live agent graph (React Flow). The active node pulses; edges animate on hand-offs.
- **Center:** an event timeline, e.g. "Keyboard Navigator: focus trap found in modal on /contact."
- **Right:** a score card, before → after, that animates as fixes get verified.
- **Tabs:**
  - *Issues:* cards with severity, WCAG SC, page count, status badge.
  - *Fixes:* side-by-side diff plus a Verified ✓ / Rejected ✗ badge, with evidence screenshots.
  - *Report.*
  - *Needs a human.*
- While queued, show the queue position.

**Other pages**
- `/r/[slug]`: read-only shareable report.
- `/dashboard` (auth): scan history.
- `/how-it-works`: agent architecture diagram, eval results table (generated from the latest CI eval run JSON), and tech stack.

**Requirements for the app itself**
- CurbCut must pass its own audit.
- Run axe in the frontend's Playwright tests.
- Support keyboard navigation and dark mode.
- Use `prefers-reduced-motion` to disable animations.

---

## 10. Safety, abuse & cost controls (must-have — this app is public)

**SSRF protection.** CurbCut opens arbitrary URLs, so:
- Allow only `http`/`https` on ports 80/443.
- Resolve DNS and reject private, loopback, link-local, and metadata IP ranges (`10/8`, `172.16/12`, `192.168/16`, `127/8`, `169.254/16`, `::1`, `fc00::/7`, etc.).
- Re-check after every redirect.
- In Playwright, use `page.route("**/*")` to abort any subresource request that resolves to a blocked range.

**Crawl limits**
- Same registrable domain only.
- 5 pages for anonymous users, 15 for signed-in users.
- 20s navigation timeout.
- Block downloads and media autoplay.
- Respect `robots.txt`.
- Identify the crawler with the user agent `CurbCutBot/0.1 (+https://<app>/bot)`.

**Rate limits** (Upstash): 3 scans/hour/IP anonymous, 10/hour/user signed in, plus a global concurrency of 2 running scans.

**Cache:** the same normalized URL within 24h returns the existing scan.

**Budgets:** `MAX_TOKENS_PER_SCAN`, `MAX_SCAN_SECONDS`, maximum vision images per page, maximum fix attempts.

**Graceful degradation**
- If all LLM providers are rate-limited, the scan completes with **deterministic findings only**, and the report shows the banner "AI analysis unavailable — showing automated checks."
- Example scans are always served from cache.

**Secrets** stay in env vars only. Commit `.env.example`; never commit `.env`.

---

## 11. Evals (run in CI)

**Fixtures**
- `fixtures/` holds about 20 static HTML pages, each with **seeded known issues**, e.g. a missing label, a 2.8:1 contrast ratio, a focus trap modal, a div-as-button, bad alt text, or skipped heading levels.
- Each page has a `fixtures/expected.yaml` listing its issues.
- Fixtures are served locally during tests.
- External benchmark: the W3C WAI "Before and After Demonstration" (BAD) inaccessible vs. accessible pages, run manually or nightly.

**Metrics** (written to `evals/results/latest.json` and shown on `/how-it-works`)

| Metric | Definition | MVP target |
|---|---|---|
| Detection recall | Seeded issues found / seeded issues | ≥ 85% |
| Detection precision | Correct findings / all findings on fixtures | ≥ 80% |
| Fix verified rate | Verified fixes / attempted fixes | ≥ 70% |
| False-verify rate | Fixes marked verified that a stricter full-page re-audit rejects | ≤ 5% |
| Honesty violations | Banned claims in the final report | 0 |
| Cost and latency | Median tokens and seconds per 5-page scan | Track only |

**CI**
- On each PR: lint (`ruff`, `eslint`), typecheck (`mypy`/`pyright`, `tsc`), unit tests (`pytest`, tool layer with no LLM), and a **smoke eval** on 3 fixtures using recorded LLM responses (cassettes) so CI is free and deterministic.
- Full eval: run manually or on a nightly schedule.

---

## 12. Repo structure

```
curbcut/
├── SPEC.md  CLAUDE.md  README.md  docker-compose.yml  .env.example
├── docs/                 # DECISIONS.md, architecture.png, demo.gif
├── apps/
│   ├── web/              # Next.js app
│   │   ├── app/  components/  lib/api.ts (generated types)  tests/
│   └── api/
│       ├── pyproject.toml  Dockerfile
│       ├── curbcut/
│       │   ├── main.py           # FastAPI app
│       │   ├── routes/           # scans.py, events.py, examples.py, me.py
│       │   ├── core/             # config.py, db.py, auth.py, ratelimit.py, ssrf.py, events.py
│       │   ├── models/           # pydantic schemas (API + agent outputs)
│       │   ├── tools/            # axe.py, keyboard.py, aria.py, vision.py, crawl.py, verify.py
│       │   ├── agents/           # agents.yaml, tasks.yaml, crews.py
│       │   ├── flows/scan_flow.py
│       │   ├── llm/router.py     # LiteLLM config + fallbacks + token accounting
│       │   └── worker.py         # arq worker entrypoint
│       └── tests/
├── fixtures/             # seeded inaccessible pages + expected.yaml
├── evals/                # run_evals.py, cassettes/, results/
├── supabase/migrations/  # SQL schema + RLS policies
└── .github/workflows/    # ci.yml, nightly-eval.yml
```

---

## 13. Build plan (7 days)

Each milestone ends with its **Definition of Done (DoD)** met and a commit.

**Day 1 — Skeleton + tools (no LLMs yet)**
- Monorepo, Docker Compose, Supabase project plus migrations, `.env.example`.
- Tools: `run_axe`, `keyboard_walk`, `aria_snapshot`, `crawl`, `ssrf.validate_url`, with unit tests against fixtures.
- **DoD:** `pytest` passes. A CLI command prints raw axe/keyboard/aria findings for a fixture page.

**Day 2 — Flow + detection crews**
- LiteLLM router with fallbacks and token accounting.
- Crews A and B with Pydantic outputs.
- Event emission to `scan_events`.
- **DoD:** `python -m curbcut.cli scan <url>` runs end-to-end through triage and prints clusters.

**Day 3 — Remediation loop + reporting**
- Fix Author, Verifier (`apply_and_retest`), retry router, Reporter, Honesty Critic.
- **DoD:** a fixture scan produces verified fixes with before/after counts and a report containing zero banned phrases.

**Day 4 — API + queue + safety**
- FastAPI routes, arq worker, SSE endpoint, Supabase JWT auth, rate limiting, cache, budgets.
- **DoD:** `curl` creates a scan, the SSE stream shows live events, and the rate limit triggers on the 4th anonymous scan.

**Day 5 — Frontend**
- Landing, live scan view (graph, timeline, score), issue and fix tabs with diffs, report, share pages, GitHub login, dashboard.
- **DoD:** the full flow works in the browser locally, and the frontend passes its own axe test.

**Day 6 — Evals + observability + deploy**
- Fixture eval suite plus CI, Langfuse traces, deploy the backend container and Vercel frontend, precompute example scans.
- **DoD:** the public URL works from a phone, CI is green, and eval results appear on `/how-it-works`.

**Day 7 — Polish + portfolio assets**
- Edge-case hardening (timeouts, huge pages, SPA sites, cookie banners).
- README with architecture diagram, eval table, and a 60–90s demo GIF/video.
- Write `docs/DECISIONS.md`: trade-offs and what you'd do with more time.
- If time remains: Fix mode (GitHub PR).
- **DoD:** a stranger can understand, try, and evaluate the project in under 2 minutes.

---

## 14. Rules for the AI coding assistant

1. Build milestones **in order**. Don't start the frontend before the CLI path works end-to-end.
2. **Tools first, agents second.** Every tool is a plain, tested Python function before it's wrapped for CrewAI.
3. All agent outputs are Pydantic models. If parsing fails, retry once with the validation error included in the prompt, then fail the task gracefully.
4. Never hardcode model names, keys, or limits. Put them in `core/config.py` and read them from env.
5. Ask before adding a dependency that isn't listed in §5. Log any approved additions in `docs/DECISIONS.md`.
6. Write a test with every tool and route. Keep LLM calls out of unit tests; use cassettes.
7. Product copy and reports must never claim legal compliance (see agent 10's rules).
8. Prefer small PR-sized changes. Summarize what changed and how to test it after each task.
9. The development machine is Windows. Keep everything runnable through Docker Compose, and avoid native compiled dependencies outside the container.

---

## 15. Interview talking points (why this is hard)

- A **closed-loop verification** design: the system grades its own fixes with deterministic checks, not with an LLM.
- **Parallel specialist agents** with typed hand-offs, plus a router-driven retry loop and budget guards.
- **Graceful degradation** across free LLM providers, with deterministic fallbacks.
- A **public, abuse-resistant deployment**: SSRF defense, rate limits, caching, a queue.
- **Measured quality**: eval metrics in CI, published on the site.
- Honest product positioning in a market where an AI vendor was fined for overclaiming.
