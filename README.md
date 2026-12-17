# Janus

An accessibility remediation crew: a multi-agent system that audits a live website, writes code fixes, **proves each fix works by re-testing it in a real browser**, and reports honestly on what still needs a human.

**Try it:** https://janus-liard.vercel.app · **How it is measured:** [/how-it-works](https://janus-liard.vercel.app/how-it-works) · [![ci](https://github.com/boyndasouth/Janus/actions/workflows/ci.yml/badge.svg)](https://github.com/boyndasouth/Janus/actions/workflows/ci.yml)

![A finished scan: the agent graph, the step timeline, an automated score of 31 before and 96 after, and the issues with their verdicts](docs/screenshots/live-scan.png)

_A scan of one seeded fixture page (local run), taken before the December 2026 redesign, so the live site looks different. Real sites score much lower and need a human for more of their issues; see [Results](#results)._

## What it does

1. **Audits** up to 5 pages of a public site (15 when signed in) with axe-core, a keyboard walk, the browser's accessibility tree and an image check.
2. **Writes fixes at the source:** small HTML, attribute and CSS patches you can review as a diff. No overlay, no runtime widget.
3. **Verifies every fix** by applying it to a fresh copy of the page in headless Chromium and re-running the same checks. A fix that leaves the problem, moves it, or causes any new violation is rejected.
4. **Reports honestly.** Every report lists what automated testing can't verify. A code gate blocks words like "compliant", "fully accessible" and "ADA certified" from any report.

Janus never says a site meets a standard. Automated checks find only some barriers; the "Referred to a human inspector" tab lists what it could not settle, plus what to always check by hand.

**Compare two scans.** After you change your site, "Scan again" audits the same pages, and the compare page lists each finding as **no longer detected**, **new** or **still detected**, by page, rule and element. Janus's suggested fixes are never applied to your site, so a change there means the site itself changed; that is why nothing is called "fixed". Findings that involve an AI decision (image reviews, judgments, possible issues) can differ between two runs of an unchanged page, so they are listed apart and not counted. Only pages audited in both scans are compared. ([DECISIONS §6](docs/DECISIONS.md))

**Download the report as a PDF.** The inspector's file downloads as a tagged PDF (headings as bookmarks, document language, alt text on the before/after screenshots), printed by the API's own Chromium with no outside requests. It keeps the withheld certificate, "What automated testing cannot tell you" and the disclaimer. Each report version is rendered once and cached; a fresh render counts against the hourly scan limit. ([DECISIONS §6](docs/DECISIONS.md))

## Architecture

```mermaid
flowchart LR
  user([Visitor's browser]) --> web["Next.js app<br/>(Vercel)"]
  user -- "POST /api/scans, SSE" --> caddy

  subgraph vm["Oracle Cloud A1 VM (Always Free, arm64) · compose.prod.yml"]
    caddy["Caddy<br/>HTTPS"] --> api["FastAPI<br/>auth, SSRF check,<br/>rate limits, cache"]
    api -- enqueue --> redis[("Redis<br/>arq queue,<br/>rate limits")]
    redis --> worker["arq worker<br/>Playwright + Chromium"]
  end

  web -- "server-side reads" --> caddy

  subgraph flow["ScanFlow (CrewAI Flow, typed state) in the worker"]
    direction LR
    plan[Crawl plan] --> detect["Detect per page<br/>axe + aria · keyboard · images"]
    detect --> cluster[Auditor clusters] --> triage[Triage Lead]
    triage --> author[Fix Author] --> verify{"Verifier<br/>re-test in browser"}
    verify -- "retry (max 2)" --> author
    verify --> audit[Combined re-audit] --> report[Reporter] --> critic[Honesty Critic + gate]
  end

  worker --> flow
  worker --> sb[("Supabase<br/>Postgres, Storage, Auth")]
  api --> sb
  flow -. "LLM calls" .-> llm["LiteLLM router<br/>Gemini → Groq → OpenRouter"]
  flow -. "OTLP spans (no content)" .-> lf["Langfuse"]
```

- The API never runs a browser; it validates the URL, applies limits and enqueues. The worker runs one scan at a time and writes every step to Postgres, which the browser streams over SSE.
- Example scans and share links (`/r/<slug>`) read from the same API; GitHub sign-in uses Supabase Auth.
- Deployment steps: [docs/DEPLOY.md](docs/DEPLOY.md).

## The agents

Janus is orchestrated with **[CrewAI](https://www.crewai.com/)**: the whole scan is one CrewAI **Flow** (`ScanFlow` in [`apps/api/janus/flows/scan_flow.py`](apps/api/janus/flows/scan_flow.py)), with typed Pydantic state and `@start` / `@listen` / `@router` steps. The fix ⇄ verify retry is a CrewAI router loop: a rejected fix goes back to the Fix Author with the Verifier's reasons, up to 2 retries.

Nine AI agents work inside the Flow. Each one's role, goal and task are defined CrewAI-style in [`agents.yaml`](apps/api/janus/agents/agents.yaml) and [`tasks.yaml`](apps/api/janus/agents/tasks.yaml). The model calls themselves go through Janus's own LiteLLM router (`RoutedLLM`) rather than CrewAI's agent executor, so every call counts against the scan's request budget, switches to the next free provider when one hits its quota, and retries at most once on invalid output. The reasons are in [DECISIONS §1](docs/DECISIONS.md#1-orchestration-a-crewai-flow-not-one-crew).

| Agent | Step | What it does | What keeps it honest |
|---|---|---|---|
| **Crawl Planner** | plan | Chooses which pages to audit, for the widest coverage of page types | must pick from the crawler's candidate list (already filtered by robots.txt, the site boundary and SSRF checks), within the page budget |
| **Keyboard Navigator** | detect | Explains what a keyboard-only user meets, from the automated Tab walk | the walk itself is code; it may cite only the evidence ids it was given, and its judgments must quote the page data |
| **Screen Reader Simulator** | detect | Reviews the accessibility tree the way a screen reader user would hear it | same rules; it may dismiss *candidate* findings, never a rule violation |
| **Vision Inspector** | detect | Judges whether each image's text alternative is accurate and useful | judges only the images it was given; its alt text suggestions always end with a person |
| **Auditor** | cluster | Groups findings from all pages into issues by root cause | only the evidence ids it was given, each finding in one issue |
| **Triage Lead** | triage | Rates impact and effort, merges duplicates, picks what to fix first | only known issue ids, no merge chains; WCAG criteria come from code, not the model |
| **Fix Author** | fix | Writes the smallest HTML, CSS or attribute change at the source | validators: only elements it was shown, no hiding content, native HTML over ARIA, minimal diffs |
| **Compliance Reporter** | report | Writes the report's claims for a web team | each claim cites evidence, issue or fix ids; numbers must exist in the scan data |
| **Honesty Critic** | honesty | Finds statements that claim more than the evidence shows | one review, one revision, then a code gate over every string; on failure a template report is published |

The **Verifier** is deliberately not an AI agent: it applies each fix in headless Chromium and re-runs the same checks in code (see below). Detection (axe-core, the keyboard walk, the aria snapshot, contrast math), scoring and WCAG mapping are code too. The models judge, group, write fixes and write prose; they never compute a metric.

## How it works

**A Flow with deterministic detection and LLM judgment.** A CrewAI Flow runs fixed steps in code, so every detection tool runs on every page. Detection is deterministic: axe-core rules, a keyboard walk (focus order, traps, focus removed by script, focus-ring pixel diff), the aria snapshot and a placeholder-label check. LLMs do the judgment work: they group findings into issues, judge *candidate* findings (they may dismiss candidates, never violations), describe images, write fixes and draft the report. WCAG success criteria, impact and the score are computed by code, so no model invents a criterion. ([DECISIONS §1–2](docs/DECISIONS.md#1-orchestration-a-crewai-flow-not-one-crew))

**Fixes are constrained before they are tested.** Code decides which issues a model may try to fix at all (focus traps, captions and `<head>` rules go straight to a human). Validators then reject fixes that touch elements the model wasn't shown, hide content, add ARIA where a native element exists, exceed a minimal diff, or invent alt text the Vision Inspector didn't suggest.

**The Verifier.** Each fix is applied on a fresh, SSRF-guarded page load and the same checks run again, matching findings by DOM element identity rather than by selector. A fix is **rejected** if the targeted finding remains, if the same rule starts failing on other elements (the problem moved), or if any new violation appears. Anything a check can't decide (axe "needs review", alt text accuracy, judgment calls) is marked **needs a human**, never verified. After the loop, all verified fixes are applied together and re-audited; a fix that fails there is downgraded. The final score comes from that re-audit. ([DECISIONS §3](docs/DECISIONS.md#3-fixing-and-verifying))

**Honesty critic and banned-phrase gate.** The report is assembled by code. The model writes only claims, each citing evidence, issue or fix ids; validators reject unknown ids, numbers that aren't in the scan data and banned phrases. A Honesty Critic reviews once and the Reporter may revise once. A final gate scans every string in the report; if AI text fails, a template report is published instead. Errors shown to visitors are a code and a plain message, never exception text. ([DECISIONS §4](docs/DECISIONS.md#4-honesty-the-critic-and-the-banned-phrase-gate))

**Budgets and safety.** A request budget per scan (40), token and time budgets, per-provider daily-quota tracking with fallback to the next free provider, SSRF checks at the API, in the worker and on every browser request and redirect, per-IP and per-user rate limits that fail closed, and a 24-hour URL cache.

## Results

From [`evals/results/latest.json`](evals/results/latest.json): a full eval run on 2026-12-09, **replayed** from recorded model replies (Gemini 3.5 Flash-Lite; 172 replayed requests, no live calls), over 20 seeded fixture pages plus a 2-page mini-site.

| Metric | Value | What it counts |
|---|---|---|
| Detection recall | 1.0 | seeded issues found / all seeded issues |
| Detection precision | 0.95 | correct findings / all findings on labelled pages (5 false positives remain) |
| Fixes verified, all attempts | 0.649 (24 of 37) | includes alt text and judgment issues, which by design always end with a human |
| Fixes verified, verifiable attempts | 0.8 (24 of 30) | excludes those; the 0.70 target applies here |
| False verifies | 0.0 | verified fixes that failed the combined re-audit |
| Honesty violations | 0 | banned phrases or unsupported claims in published reports |
| Expectation match | 1.0 (71 of 71) | each seeded issue ended as `expected.yaml` says, graded by its own finding |
| Expectation match, issue level | 0.901 (64 of 71) | the same, graded by the status of the whole issue it was merged into |
| Findings verified | 0.695 (41 of 59) | targeted findings whose fix was verified, in issues with a fix attempt |
| Partly fixed issues | 4 | fix verified for some findings, the rest left for a person |
| Tokens per 5-page scan | 20,887 (15 requests) | one measured scan of the mini-site with a 5-page budget; the crawl planner chose 4 pages. Its pages have few issues, so real sites cost more: 5 × the median per page of the fixtures is ~60,000 |

What these numbers do and don't mean:

- **The fixtures are not a held-out test.** They were written for this project and used while tuning the prompts and validators, so the scores show the system works on known cases, not how it does on unseen sites.
- **Fixtures 09–17 (added 2026-12-07) lowered the fix and expectation numbers.** On 8 fixtures the run gave 0.846 verifiable and 0.966 expectation match; the new pages bring harder cases (CSS that loses to a more specific page rule, fixable issues merged with ones that need a person). Their misses are listed in [DECISIONS.md](docs/DECISIONS.md) §9.
- **Fixtures 18–20 (added 2026-12-08)** cover ARIA misuse, lists, tab order, ids, frames and landmarks. On `f20-nested-interactive` (a link inside a button) the Fix Author declined, also on a retry with the next model: moving the link out of the button means adding a sibling element, and a fix may only replace the one element it targets. That is a limit of the fix rules, so its expectation was changed from verified to needs a human (2026-12-08); this raised expectation match from 0.958 to 0.972 without any change to what Janus does.
- **The last two misses were fixed in code (2026-12-09), not by changing expectations.** `f05-no-main-region`: the Fix Author's `<main>` draft was right but named the element `div.content` where axe had reported `div`, and the validator rejected it as "not shown"; a simple selector that names exactly one shown element is now accepted. `f12-banner-link-contrast`: the page's colour rule (`#onetrust-banner-sdk .more`) outranked any rule on `#cookie-more`, so no contrast fix could take effect; the Fix Author is now shown the page rule that wins and may change it (its first attempt still lost, its retry verified). Re-recording took 8 real requests. Expectation match went from 0.972 to 1.0 and verifiable fixes from 0.759 to 0.8, on fixtures that were used while making these changes.
- **The gap between the two expectation-match numbers is a grading change, not a model improvement.** An issue can hold findings with different outcomes (a fix verified for the form labels, while a merged-in finding has no automatic fix). Such an issue now reads *partly fixed*, and each seed is graded by its own finding. Graded by the whole issue's status, as before, the match is 0.901; that number is published too. 7 seeds differ between the two; the fixes, models and replies are the same. Separately, two seeds that duplicate another seed are graded by the seed they duplicate when the Triage Lead merges them (`fix.same_as`); without that rule the match is 0.944.
- **Replay means repeatable, not representative.** The replayed run reproduces one set of real replies exactly. Real runs of the same model vary.
- CI replays three fixtures (smoke) on every code push and pull request, and fails on any honesty violation, any false verify, an unmatched expectation, or a verifiable fix rate under 0.70.
- A nightly workflow replays the full eval (every fixture and the mini-site, no live calls) and fails if it doesn't reproduce these committed numbers.

**Real sites (dated snapshots from single runs, 3 pages each, production, 2026-12-07):**

| Site | Score before → after | Fixes verified | Needs a human |
|---|---|---|---|
| [W3C BAD "before" demo](https://janus-liard.vercel.app/r/c9YYnd3Pl65H) | 16 → 26 | 2 (page language, focus removed by script) | 6 |
| [UW Accessible University "before"](https://janus-liard.vercel.app/r/H76Vpf9hUioK) | 64 → 72 | 2 | 6 |
| [Deque University Mars demo](https://janus-liard.vercel.app/r/nsYTenXpX7v5) | 59 → no verified fixes | 0 | 4 |

These vary from run to run. On Deque Mars the production run verified 0 fixes; a later local run of the same site verified 3 (61 → 74). The score is out of 100 from automated checks only; a higher score is not a statement that a site meets any standard.

## Known limitations

- **Fixtures were used for tuning**, so the eval numbers above are not an independent test.
- **Broad clusters fail all-or-nothing.** A fix that clears 14 of 15 elements but adds one new violation is rejected (correctly), so large issues often end with a human.
- **Contrast and CSS fixes** fail validation more often than markup fixes.
- **Model variance:** Gemini Flash-Lite as Fix Author swings between runs (Deque Mars: 0 vs 3 verified fixes). The Honesty Critic catches wording and numbers through code checks, but it is lenient on meaning.
- **Declined-fix retry is unproven:** fixable issues the Fix Author declines get one call on the next model, but no eval run has triggered it yet.
- **Hosting:** the backend is one Oracle Always Free VM. Oracle can reclaim idle instances; an hourly low-priority CPU burst is a mitigation, not a guarantee ([DEPLOY.md §9](docs/DEPLOY.md#9-idle-reclaim-protection)).
- **The signed-in dashboard has no automated test** (a Supabase session can't be minted safely in tests); it was checked by hand.
- Not inspected: CSS background images, `<canvas>`, and content inside iframes (axe runs in the main document; an iframe's title and focus are checked).
- **Edge cases are bounded, not solved.** On very large pages a check can hit its time limit and the keyboard walk can stop early (both show in the scan's live log). Apps that render after a timer with no network request may be audited before they render. Cookie banners from known consent platforms are audited, then hidden for the keyboard walk and screenshots; home-made banners are audited like any other content.

## Run it locally

Everything runs in Docker Compose (developed on Windows).

```bash
git clone https://github.com/boyndasouth/Janus.git && cd Janus
cp .env.example .env        # every value has a default; see the comments

# Deterministic tools on a seeded page: no keys, no LLM
docker compose up -d --build fixtures
docker compose run --rm api uv run python -m janus.cli raw http://fixtures:8080/03-focus-trap-modal.html

# Tests and smoke evals replay recorded LLM replies: no API keys needed
docker compose run --rm api uv run pytest
docker compose run --rm api uv run python /evals/run_evals.py --smoke --out /tmp/smoke.json
```

`--out` keeps the smoke run from overwriting the published `evals/results/latest.json`. Database and Redis tests are skipped unless `TEST_DATABASE_URL` / `TEST_REDIS_URL` are set (see [CLAUDE.md](CLAUDE.md#commands)).

A full scan (`janus.cli scan <url>`) or the web app (`docker compose up --build`, then http://localhost:3000) needs at least one LLM key (`GEMINI_API_KEY`, `GROQ_API_KEY` or `OPENROUTER_API_KEY`); the web app and API also need a Supabase project (`DATABASE_URL`, `SUPABASE_*`). Without any key, `scan --no-llm` still runs detection and the template report.

**Deploy it:** [docs/DEPLOY.md](docs/DEPLOY.md) (Oracle VM with Caddy, Vercel, Supabase, Langfuse).

## Tech stack

| Layer | Technology |
|---|---|
| Agent orchestration | **CrewAI 1.15.47** (Flow with typed state, router loop) |
| LLM access | **LiteLLM 1.105.3** router: Gemini 3.5 Flash-Lite primary, Groq and OpenRouter fallbacks |
| Backend | Python 3.12, **FastAPI**, Pydantic v2, **arq** worker on Redis, `uv` |
| Browser checks | **Playwright 1.65.2** (Chromium), **axe-core 4.14.1** (vendored, hash-checked) |
| Frontend | **Next.js 16.5**, React 19, TypeScript 5.9, Tailwind CSS 4.3, React Flow (`@xyflow/react`), openapi-fetch with types generated from the API's OpenAPI schema |
| Data and auth | **Supabase**: Postgres with row-level security, GitHub OAuth (`@supabase/ssr`), Storage |
| Observability | **Langfuse** via OpenTelemetry (OTLP) |
| Tests and CI | pytest, Vitest, Playwright e2e with axe, ruff, pyright, ESLint; GitHub Actions |
| Local dev | Docker Compose |

## Hosting and free tiers

The whole project runs on free tiers ($0 budget). Limits are as recorded on the dates in [DECISIONS.md, Appendix B](docs/DECISIONS.md#appendix-b-free-tier-limits-dated); they change.

| Part | Service | Free tier used |
|---|---|---|
| Frontend | **Vercel** | — (plan not recorded in this repo) |
| API + worker | **Oracle Cloud** Ampere A1 VM | Always Free, 1 OCPU / 6 GB, behind Caddy |
| Queue | **Redis** in a container on the VM (Upstash supported but not used in production) | — |
| Database, auth, storage | **Supabase** | Free; separate dev and prod projects |
| LLMs | **Gemini**, **Groq**, **OpenRouter** | Free API tiers; per-provider daily quotas tracked |
| Traces | **Langfuse** | Hobby, 50k units/month |
| CI | **GitHub Actions** | lint, types, tests, smoke evals, secret scan |

## Observability

Each scan is one Langfuse trace: flow steps, tools, agents and LLM generations with tokens and cost. Prompts, replies, page content, URLs and user ids are never sent (an attribute allowlist enforces it). Traces are private; here is one from a fixture scan:

![A Langfuse trace tree: scan → steps → agents → LLM generations](docs/screenshots/langfuse-trace.png)

## More

- [docs/DECISIONS.md](docs/DECISIONS.md): every design decision, the alternatives, and what we'd change.
- [SPEC.md](SPEC.md): the original product and technical spec.
- [docs/DEMO.md](docs/DEMO.md): a 90-second walkthrough.
- License: [MIT](LICENSE).
