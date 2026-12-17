# Decisions log

How Janus was built and why: each decision, the alternatives, the reasons, and what we
would change. Deviations from SPEC.md, approved dependencies and pinned versions are here too.

**How to read this.** The file is grouped by theme. Each theme opens with a summary
(**Decision / Alternatives considered / Why / What we'd change**), followed by the detailed
entries written while building. Every entry keeps its origin in its heading, e.g.
_(M3, 2026-12-02)_ = Milestone 3. Dated facts (free-tier limits, request counts, eval numbers)
are true as of that date. Corrections are kept next to what they correct, never deleted.

## Contents
1. [Orchestration: a CrewAI Flow, not one crew](#1-orchestration-a-crewai-flow-not-one-crew)
2. [Deterministic detection, LLM judgment](#2-deterministic-detection-llm-judgment)
3. [Fixing and verifying](#3-fixing-and-verifying)
4. [Honesty: the critic and the banned-phrase gate](#4-honesty-the-critic-and-the-banned-phrase-gate)
5. [LLM routing, quotas and budgets](#5-llm-routing-quotas-and-budgets)
6. [API, queue, data and safety](#6-api-queue-data-and-safety)
7. [Hosting: Oracle VM, Vercel, Supabase](#7-hosting-oracle-vm-vercel-supabase)
8. [Idle-reclaim keepalive load](#8-idle-reclaim-keepalive-load)
9. [Eval design and the grading change](#9-eval-design-and-the-grading-change)
10. [Frontend](#10-frontend)
11. [Observability](#11-observability)
12. [Tooling, CI and the dev loop](#12-tooling-ci-and-the-dev-loop)
- [Appendix A: pinned versions and dependencies](#appendix-a-pinned-versions-and-dependencies)
- [Appendix B: free-tier limits (dated)](#appendix-b-free-tier-limits-dated)
- [Appendix C: real runs and milestone checks (dated)](#appendix-c-real-runs-and-milestone-checks-dated)

## 1. Orchestration: a CrewAI Flow, not one crew

- **Decision:** one CrewAI `Flow` (`ScanFlow`, typed Pydantic state) runs every step in
  code: plan → detect → cluster → triage → author_fixes ⇄ verify_fixes → final_audit →
  write_report → honesty_check. Detection tools always run; agents are LLM calls made through
  our own `RoutedLLM`, not CrewAI agents with tools. The fix retry is a Flow router loop.
- **Alternatives considered:** a single crew whose agents call the tools; CrewAI `BaseLLM`
  inside crews; a retry loop inside one `remediate` step.
- **Why:** deterministic steps must run every time, not when an agent chooses to. In crewai
  1.15.47, `BaseLLM` is sync-only in practice, adds hidden converter retries (breaking the
  "retry once" rule and the free-tier budget) and stacks its retries on LiteLLM's. The
  router loop was proven on the installed version before Milestone 3 (`scripts/loop_test.py`).
- **What we'd change:** re-check CrewAI's async path on a newer release (the spike found
  `akickoff` still calls the sync `call()` in a thread); if it becomes native, part of the
  `RoutedLLM` glue could go back into CrewAI.

### Spike: `scripts/crewai_spike.py` (offline; scripted BaseLLM + LiteLLM mocks) _(M2, 2026-12-01)_
Confirmed against installed source:
- **Flow:** `from crewai.flow.flow import Flow, start, listen, router, or_`. `Flow[PydanticState]`
  works with `async def` steps and `kickoff_async()`. The state gets an auto `id`. Three crews
  `asyncio.gather`ed inside one step ran concurrently (0.6 s for 3 × 0.5 s calls).
- **BaseLLM contract:** an abstract `call(messages, tools, callbacks, available_functions,
  from_task, from_agent, response_model)`, plus an optional `acall` with the same signature.
  It is a Pydantic model (`PrivateAttr` for runtime state). CrewAI passes `response_model` (the
  task's `output_pydantic`). Messages are `[{role, content: str}]`.
- **`Crew.akickoff()` still calls the sync `call()`, in a worker thread.** `AgentExecutor` is itself
  a Flow and runs its sync LLM step via `to_thread`. `aget_llm_response` exists but is unused in
  1.15.47. The same holds for `Agent.kickoff_async(response_format=...)`.
- **CrewAI wraps every subclass `call`/`acall` in its own rate-limit retry** (3 attempts, 1–8 s
  backoff). It classifies by walking `__cause__`/`__context__`, so an error raised inside
  `except RateLimitError` is retried again on top of LiteLLM's retries. Raising outside the
  `except` block gives 1 attempt.
- **Hidden conversion calls:** unparseable output led to 3 LLM calls (converter retries) before
  a result came back.
- **Guardrails:** `guardrail=fn, guardrail_max_retries=1` retries exactly once, and the guardrail's
  error text appears in the retry prompt. When exhausted, a plain `Exception` is raised. The
  callable must have **no** return annotation, or `typing.Tuple[bool, Any]` without postponed
  annotations.
- **Usage:** `crew.usage_metrics` is all zeros for a custom LLM, so accounting must be our own.
- **Multimodal:** `Task.input_files` / `Agent.kickoff(input_files=)` need the `crewai_files`
  package, which is not installed (another dependency). `Agent(multimodal=True)` is deprecated.
- **Telemetry:** `CREWAI_DISABLE_TELEMETRY` (also `CREWAI_DISABLE_TRACKING`, `OTEL_SDK_DISABLED`,
  which we must not set because Langfuse uses OTel). Set in compose.
- **LiteLLM Router:** `from litellm.router import RetryPolicy` with keyword fields
  (`RateLimitErrorRetries`, `DefaultRetries`, …). A 429 on the primary fell back to the next
  group. `resp.model` and `_hidden_params["custom_llm_provider"]` identify which model served the
  call. When everything fails it raises `litellm.exceptions.RateLimitError`. Mock a 429 with
  `mock_response="litellm.RateLimitError"` (an exception instance fails: the router re-creates it
  from the class). Mock usage is present. `completion_cost` is 0.0 for unknown models.
  `supports_vision("gemini/gemini-2.5-flash")` is True.

### Decision: specialists call RoutedLLM directly (plan amendment 2) _(M2, 2026-12-01)_
`BaseLLM` works, but in 1.15.47 it is awkward for us:
- it is sync-only in practice, so we would need a thread-safe ledger, a cross-thread
  `emit_event` bridge, and a sync router path
- hidden converter retries break the "retry once" rule and the free-tier budget
- CrewAI's retry stacks on LiteLLM's
- vision would need `crewai_files`

The docstring claims `akickoff` is native async; that mismatch is likely to change between patch
releases. **Therefore** agents call `RoutedLLM.acomplete(messages, response_model)` on the Flow's
event loop. We run our own validate, retry once with the validation error, then degrade. Every
call is counted, and image parts go straight to Gemini. CrewAI stays for the Flow (`ScanFlow`,
typed state, router loop in Milestone 3). Agent role, goal and backstory still live in
`agents/agents.yaml` / `tasks.yaml` and are rendered into the system and user messages.

### Agents (`agents/agents.yaml`, `agents/tasks.yaml`, `agents/crews.py`) _(M2, 2026-12-01)_
- **No CrewAI tool wrappers.** Because the Flow runs every detection tool (decided at plan time)
  and agents call `RoutedLLM` directly (spike decision), agents never call tools. The planned
  `BaseTool` wrappers over a cache would add nothing, so they were dropped. Agents get
  evidence digests and tool output (focus order, ARIA snapshot, image crops) as input.
- **Prompts live in YAML** (role, goal and backstory per agent, plus a task template), in the
  shape of CrewAI's config files, so they can be edited without code changes.
- **Untrusted page content is fenced in `<page_data>` tags.** This covers crawl candidates,
  focus order, the ARIA snapshot and image metadata, and the shared system rules tell the model
  to treat that text as data and never follow instructions inside it (prompt-injection
  defence). Context validators are the second line: output can only reference ids, URLs and
  selectors that were in the input.
- **Inputs are capped per agent** by `AGENT_MAX_INPUT_CHARS` (default 12,000), with an explicit
  "truncated" marker.
- **`inspect_images` makes no model call when no images were captured.**

### ScanFlow + `cli scan` (`flows/scan_flow.py`, `flows/run.py`, `render.py`) _(M2, 2026-12-01)_
- **Steps:** `plan → detect → cluster → triage` (SPEC §6 through triage). The Auditor is its
  own `cluster` step, because clustering is cross-page.
- **Wiring:** CrewAI's `Flow` is a Pydantic model, so runtime dependencies (browser, agents,
  ledger, emit) are a `PrivateAttr` set with `bind()`. Only plain inputs go through
  `kickoff_async(inputs=...)`. `suppress_flow_events=True` silences CrewAI's console panels.
- **detect, per page:**
  - Three collectors run in separate guarded browser contexts: axe+aria, keyboard and images.
    They are limited by `PAGE_COLLECTION_PARALLELISM`, and pages by `MAX_CONCURRENT_PAGES`.
    Both default to 1 (production); tests use 2 and 3.
  - Then the three specialists run concurrently through `asyncio.gather`.
  - A failed tool records `tool_errors` and the page continues. A specialist failure keeps
    that page's deterministic evidence.
- **Degradation:**
  - `LLMUnavailableError` sets `ai_unavailable` and emits `ai.unavailable` once.
  - `BudgetExceededError` sets `partial_reason`; pages not started before the wall-clock budget
    ran out are listed in `skipped_pages`.
  - `OutputValidationError` records an agent failure.
  - In every case later steps use the deterministic answer (plan, baseline clusters, baseline
    triage).
  - `CassetteMissError` is re-raised: in replay mode it's a test failure.
- **Crawl Planner** is called only when there is more than one candidate. Otherwise the
  deterministic plan (one page per URL pattern) is used.
- **CLI:** `scan <url> [--pages N=2] [--json] [--no-llm] [--quiet]`. It prints ranked clusters,
  notices (AI unavailable, partial, rejected agent output), LLM requests and tokens per
  provider and per agent, and the disclaimer. `--pages` is limited to 1..PAGE_BUDGET_AUTH.
- **Fixtures:** compose gains `fixtures-site` (port 8081), which serves `fixtures/site` from its
  own root, because the mini-site's links, robots.txt and sitemap assume `/`.
- **Known crawl quirk (Milestone 1 tool):** `/index.html` and `/` count as different URLs, so a
  deterministic plan can spend a page on a duplicate. With an LLM, the Crawl Planner can skip
  it. Candidate fix later: normalise `index.html` in `crawl.normalize_url`.

### Retry design: router loop (`scripts/loop_test.py`) _(M3, 2026-12-02)_
A toy Flow with no LLM, in the SPEC §6 shape: `triage` (`@start`) →
`@listen(or_(triage, "retry")) author_fixes` → `@router(author_fixes) verify` → `"retry"` |
`"report"` → `@listen("report") write_report`. Scripted outcomes: issue a passes on attempt 1, b on
attempt 2, c never. Result on **crewai 1.15.47**:
```
trace   : triage | author['a', 'b', 'c'] | verify->retry | author['b', 'c'] | verify->retry | author['c'] | verify->report | report
attempts: {'a': 1, 'b': 2, 'c': 3}
status  : {'a': 'verified', 'b': 'verified', 'c': 'needs_human'}
reports : 1
```
`or_(step, "retry")` re-triggers on every router emit; the `@start` step runs once; the router
runs again after each re-run of the step it listens to; `"report"` fires once. A second fresh
instance gives the same trace. **Decision: the router-loop design from SPEC §6**, not a retry
loop inside one `remediate` step.

## 2. Deterministic detection, LLM judgment

- **Decision:** axe-core, the keyboard walk, the aria snapshot, the focus-ring pixel diff and
  the placeholder-label check produce evidence. LLMs cluster findings, judge *candidates*
  and describe images; they can dismiss only candidates, never violations. WCAG SC, impact,
  confidence and score are computed by code.
- **Alternatives considered:** let an LLM read the page and list issues; rely on the Screen
  Reader Simulator for label problems.
- **Why:** findings must be reproducible, testable against fixtures and never carry an
  invented success criterion (SPEC §14). The Verifier needs the same deterministic checks to
  re-run after a patch. When the LLM missed fixture 01's placeholder label, the check moved
  into code.
- **What we'd change:** CSS background images and `<canvas>` are not inspected; `/index.html`
  and `/` count as two URLs. SPEC's Day 7 edge-case hardening (huge pages, SPAs, cookie
  banners) was done after Milestone 7; see "Edge-case hardening" below.

### Aria snapshot API _(M1, 2026-12-01)_
- **Aria snapshot API.** `page.accessibility` no longer exists. Playwright 1.65 exposes
  `Page.aria_snapshot()` / `Locator.aria_snapshot(*, boxes, depth, mode: "ai"|"default", timeout)`
  returning a YAML **string**. We use `mode="default"` and parse it.

### axe tags _(M1, 2026-12-01)_
- **axe tags.** WCAG 2.1 AA tags (`wcag2a,wcag2aa,wcag21a,wcag21aa`) plus best-practice rules.
  Best-practice findings (`heading-order`, `region`, …) carry `best_practice: true` and no WCAG SC,
  so nothing gets a made-up success criterion.

### Severity, placeholder labels, focus visibility _(M1, 2026-12-01)_
- **Accessibility severity honesty.** Aria and keyboard findings carry `confidence`:
  `violation` / `candidate` / `best_practice`. Skipped heading levels and missing `main` are
  best practice (no SC); generic link text is a 2.4.4 *candidate* (context may satisfy it).
- **axe `label` rule** accepts a non-empty placeholder as a label; placeholder-only inputs are
  therefore an LLM-judgment item (3.3.2), not a deterministic finding.
- **Focus visibility.** Pixel diff (Pillow) of the padded element box focused vs blurred.
  If a script re-focuses the element after blur, the result is `unknown`, not `invisible`.
  Fixtures show 0 px for removed outlines vs 330–640 px for real rings (threshold 10).

### Vision tools (`tools/vision.py`) _(M2, 2026-12-01)_
- **Images listed:** `img`, `input[type=image]`, `[role=img]`, and inline `<svg>` only when it
  has `role="img"` or an accessible name (unnamed icon SVGs are noise). CSS background images
  and `<canvas>` are not listed; this is a known limit, stated in the module docstring.
- **`alt_flags`** (missing, filename, generic, too_long, empty_but_linked) are deterministic
  *prioritisation hints*, not findings. Missing alt is axe's `image-alt`; whether alt text is
  accurate is the Vision Inspector's judgment.
- **Capture order:** flagged → plausible alt → decorative, each in document order. Capped by
  `MAX_VISION_IMAGES_PER_PAGE` (default 3). Images smaller than 8 px, or hidden, are never
  captured.
- **Crop size:** crops are downscaled to `VISION_MAX_IMAGE_PX` (default 768) on the longest
  side, to bound vision tokens per image.
- **Shared selector JS:** `tools/dom_js.py` (`SELECTOR_JS`) is shared with `keyboard_walk`, so
  both tools produce identical selectors.

### Evidence, agent outputs, clustering (`models/evidence.py`, `models/agents.py`, `agents/`) _(M2, 2026-12-01)_
- **EvidenceItem** is the single shape for findings from axe, aria, keyboard and vision, with
  stable IDs: `axe:p0:<rule>` (`:review` for axe `incomplete`), `aria:p0:<n>`, `kb:p0:<n>`,
  `vis:p0:<n>`, and `…:j<n>` for specialist judgments. SC, confidence, impact, pages and
  selectors always come from evidence.
- **Axe `incomplete` ("needs review")** becomes *candidate* evidence rather than being dropped.
  Vision verdicts and specialist judgments are always *candidate*, never *violation*.
- **Specialists can dismiss only candidates** (`false_positive`); violations always survive.
- **LLM-judgment kinds have a fixed SC map** (`JUDGMENT_SC`, `VISION_VERDICTS`).
  `placeholder_as_label` matches `fixtures/expected.yaml`. Judgments must quote the input
  exactly (`quote`) and may cite only selectors from the input, so the Screen Reader Simulator
  also gets the page's focus stops.
- **Validators use Pydantic `context`** (via `RoutedLLM.complete(context=...)`):
  - CrawlPlan URLs must be among the crawl candidates (no SSRF surface).
  - Evidence and cluster IDs must exist.
  - A piece of evidence can be in at most one cluster.
  Unknown extra keys in LLM output are ignored, never trusted.
- **Computed by code:** cluster SC, impact, confidence, pages, page count and selectors; triage
  reach, score and priority; top-N selection. Score = user_impact × reach factor (1 + 0.25 per
  extra page, capped at 3) × effort (low 1.0, medium 0.8, high 0.6) × confidence (violation 1.0,
  candidate 0.75, best practice 0.4).
- **Baseline** (no LLM): one cluster per (source, kind) across pages; impact gives user_impact
  and effort is medium. Evidence the Auditor leaves out still gets a baseline cluster, so
  nothing is dropped. `TRIAGE_TOP_N` defaults to 8.

### keyboard_walk: focus removed by script _(pre-M3 fixes, 2026-12-02)_
- **keyboard_walk: focus removed by script.**
  - **Detection:** a capture-phase `focus` listener on `document` runs before the element's
    own `onfocus` handler. When a Tab leaves focus on `<body>` although a focus event fired,
    the element that received focus is recorded as `focus_removed`, and the walk continues
    (Chromium keeps the sequential-focus starting point there).
  - **Mapping:** WCAG failure F55, SC 2.1.1, 2.4.7 and 3.2.1, confidence violation, impact
    serious.
  - **End of walk:** `<body>` with no focus event means the walk passed the end of the page. It
    is `wrapped` when focus returns to the first stop, or after two empty Tabs as a safety stop.
  - **Fixture:** `fixtures/06-focus-removed.html` reproduces the W3C BAD pattern.
    `must_not_flag` asserts that elements after the blurring links aren't reported as
    "never reached".

### Page loads: DOMContentLoaded + settle, one retry, not_audited _(pre-M3 fixes, 2026-12-02)_
- **Page loads: DOMContentLoaded + settle, one retry, `not_audited`.**
  - **Load strategy:** `open_page` now navigates with `wait_until=NAV_WAIT_UNTIL`
    (default `domcontentloaded`). It then waits up to `NAV_SETTLE_MS` (1.5 s) for the load event,
    returning early when it fires. Before this, a slow subresource could time out the whole
    collector on `load`; on W3C BAD, axe and images both failed this way.
    `PageSession.load_settled` records whether the load event fired in time.
  - **Retry:** a navigation timeout is retried `NAV_RETRIES` times (default 1), each time on a
    fresh page in the same guarded context. Retrying on the same page failed with
    `net::ERR_ABORTED`: the timed-out request was still pending in the SSRF route guard, and its
    late abort cancelled the retry.
  - **`not_audited`:** a page that no collector could open, or that the time budget skipped, is
    marked `not_audited` with a reason. The CLI lists it under "NOT audited", and the scan
    status becomes `partial`. The output never says "no issues found" for a page that wasn't
    checked. If only some collectors fail, the page is still audited and the failures are
    listed under `tool_errors`.

### Edge-case hardening: huge pages, late-rendering apps, cookie banners _(2026-12-07)_
Measured first, on a synthetic 0.8 MB page (4,000 table rows) on the dev machine: axe 23 s,
aria snapshot 14 s, keyboard walk 58 s for 60 Tabs, images 10 s, against a 300 s scan budget.
- **Huge pages.**
  - `sel()` (`tools/dom_js.py`) was quadratic: for each ancestor it filtered all of the
    parent's children, so every cell of a 4,000-row table walked 4,000 siblings. Sibling
    positions and id lookups are now cached per `page.evaluate` call; output is identical
    (a test compares about 450 selectors with the old builder), so recorded prompts and
    cassettes are unaffected. The keyboard walk's element scan: 21.9 s to 5.7 s. The focus
    listener outlives one call, so it calls `resetSel()` on each event.
  - Each check on a page has a time limit (`TOOL_TIMEOUT_S`, 60 s): `page.evaluate` has no
    timeout of its own, so axe on a huge DOM could hold a page until the scan budget ran out.
    A slow check now fails alone as `check_timeout`; the page's other checks still run.
  - The keyboard walk stops tabbing after `KEYBOARD_WALK_MAX_S` (40 s) and keeps its stops
    (`ended_by: time_limit`): about 0.4 s per Tab goes to the two focus screenshots on a big
    page, and a partial walk beats none.
  - Not done: capping axe nodes per rule. Detection already keeps at most `MAX_SELECTORS`
    per finding with the full count, the raw result is never stored, and capping inside
    `run_axe` would let the Verifier miss a target or a new violation (a false verify).
- **Late-rendering single-page apps.** After the load wait, `open_page` waits (bounded,
  never raising) for fetch/XHR/script requests to finish (`NAV_IDLE_MS` 2.5 s, none started or
  ended for `NAV_IDLE_QUIET_MS` 100 ms), then for nodes or text to stop changing
  (`NAV_DOM_QUIET_MS` 300 ms, at most `NAV_DOM_QUIET_MAX_MS` 2 s), watched by an init script
  from document start. `PageSession.render_settled` says whether both went quiet.
  - Alternative tried first: Playwright's `networkidle`. It costs 0.5 s on every static
    page, and analytics beacons keep real sites from ever reaching it, so most loads would
    wait out the cap; the suite went from 291 s to 710 s. Tracking only requests that can
    change the page: 0.28 s per static load, and the suite took 448 s.
  - Style-only changes (carousels) are ignored by the DOM wait. A render started by a plain
    timer with no request is still missed.
  - Race found by a flaky test: a request made during parsing can be reported just after
    navigation returns, so the quiet time counts from the start of the wait.
- **Cookie banners** (owner's choice: audit, then hide). axe and the accessibility tree audit
  a banner as it is. The keyboard walk and image screenshots run with a banner from a known
  platform (`tools/consent.py`: OneTrust, Cookiebot, Didomi, Usercentrics and others, matched
  by root element) hidden by injected CSS, then shown again, so later checks on the same page
  see it; the Verifier's keyboard walk does the same. Nothing is clicked and no consent is
  given. The page records the platform and the report adds a "check the cookie banner by
  keyboard and screen reader" checklist item.
  - Why: a modal consent dialog keeps focus until a choice is made, which the walk reported
    as a focus trap, and it covers the screenshots.
  - Alternatives: flag only (results near the banner stay misleading); click "Reject" (the
    most realistic page, but JanusBot would click buttons, against the /bot page).
  - Home-made banners are audited as-is: guessing could hide real content. The platform
    selectors are best effort, checked against a fixture only.

### Placeholder-only labels detected in code _(pre-M3 fixes, 2026-12-02)_
- **Placeholder-only labels are detected deterministically.**
  - **What:** `aria_snapshot` also runs a DOM check for input, textarea and select elements
    that have a placeholder but no programmatic label: no `label[for]` or wrapping label (via
    `el.labels`), no non-empty `aria-label`, and no `aria-labelledby` that resolves to text.
  - **Excluded:** hidden, disabled, zero-size and aria-hidden elements, and button-like or
    checkbox/radio/file/range/color inputs.
  - **Evidence:** each hit is a `placeholder_as_label` candidate with its selector, mapped
    through the existing `JUDGMENT_SC` lookup to SC 3.3.2.
  - **Why:** the Screen Reader Simulator (gpt-oss-120b) missed fixture 01's seed. It is now found
    without an LLM.

## 3. Fixing and verifying

- **Decision:** code decides what can be fixed before any AI call. The Fix Author writes
  only constrained html / attr / css edits, checked by validators (shown selectors only, no
  hiding, native over ARIA, minimal diffs, Vision-only alt text, `<label for>` over a copied
  aria-label). The Verifier applies each fix on fresh page loads, matches findings by DOM
  identity, and rejects a fix that leaves the problem, moves it, or adds any new violation.
  A combined re-audit of all verified fixes downgrades false verifies. Anything a check
  cannot decide goes to a human.
- **Alternatives considered:** trusting the model's fix; asking an LLM whether a fix worked;
  matching by selector strings; accepting a fix that clears most of a cluster.
- **Why:** a false "verified" is the worst failure this product can have, so the false-verify
  rate is a CI gate and must stay 0. Alt text and judgments always end with a human because
  axe can see that text exists, not that it is accurate.
- **What we'd change:** broad clusters fail all-or-nothing (a fix that clears 14 of 15
  elements but adds one new violation is rejected, correctly); splitting them before fixing
  would be the next step. Contrast/CSS drafts fail validation more often. Flash-Lite as Fix
  Author varies between runs (Deque Mars: 0 verified in the prod example, 3 in a local
  re-run).

### Fix Author (`agents/fix_author.py`, `agents/fix_rules.py`, `agents/fixability.py`) _(M3, 2026-12-02)_
- **Code decides what can be fixed, before any LLM call** (`FIX_PLAN`: finding kind → allowed
  patch types, and the deterministic check that proves it). With no AI call:
  - focus traps, focus order, images of text, `<head>` rules and media captions go to
    `needs_human`
  - images the Vision Inspector didn't describe go to `needs_human`
  - accessibility-tree findings with no selector that axe reports per element (`unnamed_*`,
    skipped heading, missing main) are `not_attempted`, with a reason that names the axe rule
  - unknown rules are `not_attempted`
- **What the model writes:** only `FixAuthorOutput`, with html / attr / css edits. Code fills in
  the WCAG SC, the before-HTML (from `element_snapshots`, taken on a fresh load before any
  check runs) and the applied after-HTML. `FIX_BATCH_SIZE` (4) issues go in one call.
- **Rules enforced as validators** (retry once with the error, then `needs_human`):
  - targets are only (page, selector) pairs the model was shown; an html edit replaces only an
    element shown in full
  - `after_html` is exactly one element. Labels are written as a wrapping
    `<label>Text <input…></label>` or `aria-labelledby` to existing text; the prompt says so and
    a sibling label fails validation.
  - no added aria-hidden, role=presentation/none, hidden, inert, tabindex=-1 on controls, or
    hiding CSS; no removed images or controls
  - no added role that has a native element (role=img on svg is allowed)
  - changed characters ≤ `FIX_MAX_DIFF_CHARS`, CSS ≤ `FIX_MAX_CSS_CHARS`
  - alt text and image names must equal the Vision Inspector's suggestion
  - no added script/style/iframe, `on*` handlers or `javascript:` URLs; CSS is plain rules on
    shown selectors
  - Counts are compared with the before-HTML, so fixture 06's existing `onFocus` and
    `javascript:` links don't count against a fix.
- **Wording:** new name text not found on the page is recorded in `wording_review`. The report's
  checklist then asks a person to confirm it.

### Verifier (`tools/verify.py`) _(M3, 2026-12-02)_
- **Per page:** a fresh guarded load. Run the checks (the fair "before" for that load), patch the
  live DOM, then re-run the same checks.
- **Matching:** findings are matched to targets by DOM element identity (marked before the patch,
  then re-pointed at replacements), not by selector strings, which change when an element is
  replaced.
- **Keyboard checks** apply the patch on a *second* fresh load. A walk that tabbed past the end
  of the page leaves focus outside the document, so a second walk on the same page finds no
  stops.
- **Rejected** when:
  - the targeted finding remains
  - the targeted rule starts failing on *other* elements (the problem moved; fixture 07's
    heading renumber)
  - any new violation-confidence finding appears (diffed per rule/kind)
  - the patch can't be applied
- **New best-practice or candidate findings** are warnings only.
- **`needs_human`** when:
  - a check is undetermined (axe "needs review", focus visibility unknown)
  - the finding didn't reproduce on the fresh load
  - the fix sets alt text (an axe alt rule or a Vision verdict): axe can see alt text exists,
    not whether it's accurate
  - the issue was a specialist judgment with no re-check
- **Combined re-audit (`final_audit`):** all verified fixes are applied together on fresh loads,
  then axe, aria and the keyboard walk run again. A fix that fails, moves a problem, or comes
  with new violations is downgraded to `needs_human` (`combined_ok=False`). This is what the
  false-verify rate counts. A second pass runs without the downgraded fixes. `score_after`
  comes from this re-audit.
- **Evidence:** PNGs of the targets before and after, in `EVIDENCE_DIR/<scan_id>/`
  (git-ignored; Supabase Storage in Milestone 4).

### Remediation loop (ScanFlow) _(M3, 2026-12-02)_
- `triage → prepare_fixes → author_fixes ⇄ verify_fixes (router: "retry" | "report") →
  final_audit → write_report → honesty_check`.
- **Retries:** at most 1 + `FIX_MAX_RETRIES` (2) attempts. The rejection reason (capped at
  `FIX_FEEDBACK_CHARS`, inside `<page_data>`) goes back to the Fix Author. A safety limit on
  rounds guarantees the loop ends.
- **Before every Fix Author call:**
  - AI usable
  - `ledger.check()`
  - `MAX_LLM_REQUESTS_PER_SCAN`
  - enough time left for a fix round plus the report (`FIX_ROUND_RESERVE_S` +
    `REPORT_RESERVE_S`)

  A budget stop sets `remediation_stopped`, so the scan status is `partial`. AI being
  unavailable is not partial: fixes are simply not attempted, and the report says why.
- **Request budget:** the ledger counts every logical call, including validation retries.
  LiteLLM's internal HTTP retries aren't visible to it, so real runs use `LLM_NUM_RETRIES=0`.

### Duplicated label text (the Milestone 5 gap) _(M6, 2026-12-03)_
- **The gap:** wrapping `#topic` in `<label>Topic …</label>` verified, because axe `select-name` stopped firing, while `<span class="hint">Topic</span>` stayed visible. The text showed twice.
- **Snapshot** (`tools/dom.py`, `ElementSnapshot.label_sources`):
  - For a form control, it records up to 2 visible, non-interactive text elements beside it (previous and next sibling), each with a unique selector and its full markup.
  - A `<label>` that already labels a control is not offered.
  - The Fix Author sees these as "visible text beside it (full element, editable)", and they become shown selectors (`fix_author.editable_snapshots`).
- **Preferred fix:** an html edit that turns that text into `<label for="id">`. The `html` patch type may now include attr edits, e.g. to add an id to a control that has none; `attr` and `css` stay pure. `aria-labelledby` pointing at the text is still allowed.
- **Validator** (`fix_rules._duplicate_labels`): rejects a `<label>` wrap whose added text equals a label source left unedited. The normalisation (case, spaces, trailing `:`/`*`) matches the Verifier's.
- **Verifier** (`label:duplicate-text`, `tools/verify.py`):
  - Runs after every patch whose marked nodes are, or contain, form controls.
  - Collects each control's visible labels (`control.labels` and `aria-labelledby` targets), minus the control's own text such as options.
  - Fails when another visible element within the control's grandparent, outside every label, has the same text, and that duplicate wasn't already on the page before the patch. A failure rejects the fix.
  - The check is recorded even when it passes, so verified label fixes show it.
- **Fixture 08** (`08-label-duplicates.html`): a hint beside a select, a hint beside an input with no id, an input with no visible text where wrapping is correct, and a correctly labelled control (`must_not_flag`).
- **Re-recorded (2026-12-03, real models):** Fix Author cassettes for fixtures 01/02/03/04/06/07 and the mini-site. The prompt text is part of the key, so every earlier Fix Author cassette was stale and is removed. Flash-Lite now writes `<label class="hint" for="email">Email</label>` and the same for `#topic`.
- **Requests that day:** 2 (llm-check) + 12 (recording). Smoke evals are unchanged: 0.625 / 0.833, false verify 0.

### One invalid fix no longer sinks the Fix Author batch _(M6, 2026-12-03)_
- **Validation per draft.** `FixAuthorOutput` now validates each `FixDraft` on its own (`fix_rules.split_errors`).
  - Output-level errors still fail the whole reply and use the client's one retry: unknown or repeated cluster ids, and malformed JSON or schema.
  - A draft that breaks a rule is removed from `fixes`, and its errors go to `output.invalid`.
- **One validation retry for the invalid issues only** (`Agents.author_fixes`). The retry is a fresh Fix Author call for just those issues, with each issue's errors in its `<page_data>`.
- **The retry budget is unchanged: at most 2 calls per batch.**
  - The retry call gets no retry of its own (`RoutedLLM.complete(max_attempts=1)`).
  - It is skipped when the first call already used the retry on a malformed reply.
  - Its answers are merged into the valid drafts (`merge_retry`).
- **What a still-invalid issue gets:** needs-a-human with the public `invalid_output` message. The others go on to verification.
- **Events:**
  - `llm.invalid_output` (`fields: ["fixes"]`) marks a draft-level failure.
  - The retry's `agent.*` events carry `validation_retry: true`. This is a new `AgentPayload` field, with OpenAPI and `lib/api.ts` regenerated.
- **Tests:** per-draft validation and merging (`test_fix_rules`); the retry, budget and no-retry-of-a-retry (`test_crews`); and a fixture 01 flow where the label draft is invalid while the placeholder fix still verifies, with the retry either failing or correcting it (`test_scan_flow`).
- **Fixture 05 re-recorded (4 + 2 real requests):**
  - Flash-Lite's `<html>` edit is dropped. `lang` and the heading fix now verify; before, 0 of 5 were attempted.
  - Its retry reply for the two landmark issues was malformed, so those need a human.
- **Cassette cleanup:** cassettes that no replay loads any more were removed, checked by running the full eval in replay with a load tracker and then the whole test suite.

### Fix Author on Deque Mars: what actually happened _(pre-M7 polish, 2026-12-07)_
- **Prod example (0 verified):** the Fix Author made 6 calls (3 rounds × 2). Every round's first reply failed with `llm.invalid_output` fields `(root)`. Langfuse shows output tokens 3,460 / 2,772 / 741 against the 4,096 cap, so nothing was truncated. Per cluster:
  - Two broad clusters had fixes rejected by the Verifier. One added a new `landmark-unique` failure (a correct rejection); the other fixed only part of a keyboard cluster.
  - A contrast fix failed per-draft validation twice.
  - The `html-has-lang` cluster was left out of the reply: the only plainly fixable issue that was declined.
- **One local re-run (record mode, `LLM_NUM_RETRIES=0`, cassettes kept out of the repo, 22 requests):** the raw replies show the `(root)` cause.
  - Pydantic reports **malformed JSON** as `json_invalid` with an empty location. Flash-Lite closed the object early and appended a stray `],"cannot_fix":[]}`, although JSON mode (`response_format: json_object`) was requested.
  - Both affected drafts were `css` fixes. Their JSON strings contain CSS braces.
  - In that run the scan verified 3 fixes (61 → 74). The only true declines came after two rejected attempts.

### Parsing tolerance for a stray tail (not a weakening of validation) _(pre-M7 polish, 2026-12-07)_
- **Rule:** when a reply is a **complete, valid JSON object followed by stray characters** (`json.loads` "Extra data"), the client parses that object and ignores only the tail.
- **What doesn't change:** the object goes through the same schema validation, per-draft rule validation and Verifier as any reply.
- **Not tolerated:** any other JSON error (missing or unbalanced brackets, bad values, an array or scalar first). Nothing is repaired or guessed.
- **Visibility:** each case emits `llm.json_tail_ignored {attempt, chars}` (the tail's length, never its text) and a `llm.json_tail_ignored` span with `janus.llm.json_tail_chars` in Langfuse.
- **Seen in real data:** the full eval re-recording hit it once, on fixture 02 (a contrast fix). The reply was `{"fixes":[…]}, "cannot_fix": []}`; the fix was then verified by the Verifier as usual.
- **Prompt (owner-approved wording):** one JSON object and nothing after it; exactly one entry per issue even across pages; braces inside css strings don't close anything in the JSON.

### `<label for>` over aria-label _(pre-M7 polish, 2026-12-07)_
- **Rule:** the validator rejects an aria-label on a form control when the aria-label **contains text shown beside that control** (`label_sources`). That text should become the control's `<label for>`.
- **WCAG basis:** a visible label that differs from the accessible name is a 2.5.3 Label in Name problem.
- **Narrow on purpose:**
  - `label_sources` only holds visible, non-interactive sibling elements (rendered text, never placeholder or title), and skips a `<label>` that already labels a control.
  - An aria-label beside unrelated help text ("Format: …"), or on a control with no visible text beside it (fixture 08 `#age`), stays allowed.
  - aria-labelledby to the visible text stays allowed.
- **Result:** Flash-Lite on fixture 08 now turns both hints into `<label for>` (adding the ids) and uses aria-label only on `#age`.

## 4. Honesty: the critic and the banned-phrase gate

- **Decision:** the report is built by code. The LLM writes only claims, each citing
  evidence, cluster or fix ids; validators reject unknown refs, numbers that aren't in the
  scan data and banned phrases ("compliant", "fully accessible", "ADA certified"). The
  Honesty Critic gets one review and one revision; a final gate scans every string, and AI
  text that fails is withheld for the template report. Public failures are a code plus a
  plain message, never exception text.
- **Alternatives considered:** an LLM-written report checked only by an LLM; prompt rules
  alone; showing raw errors.
- **Why:** an AI accessibility vendor was fined for claiming WCAG compliance (SPEC §1).
  Code checks are reliable for wording and numbers, and a template report is always
  available, so a failed check never fails the scan.
- **What we'd change:** the Critic (Flash-Lite) is lenient on meaning: an early fixture 01
  draft said "applied fixes for 4 issues" when 3 were attempted, and passed. Code checks
  catch wording and numbers, not semantics. Class selectors (`.ada-compliant`) in prose are
  still scanned by the gate.

### Reporting (`agents/report.py`, `core/honesty.py`, `agents/checklist.py`) _(M3, 2026-12-02)_
- **Built by code:** the report itself, the scores, page lists, statuses, verified fixes and the
  "what automated testing can't tell you" checklist (`manual_checklist.yaml`). The LLM writes
  only claims (`ReportDraft`), and each claim must cite evidence, cluster or fix ids (or "scan").
- **Code validators on the draft:**
  - **Banned phrases:** a case-, space- and hyphen-insensitive substring match, so
    `non-compliant` and `ADA-certified` are caught.
  - **Unknown refs** are rejected.
  - **Numbers must come from the scan data.** Always allowed: WCAG 2.0/2.1/2.2, SC ids, the
    score scale 100, numbers inside page URLs, and finding/cluster ids.
- **Honesty Critic:** one review. Any flag triggers one revision. Flagged claims that the
  revision left word for word, or every flagged claim when no revision was possible, fall back
  to the template text.
- **Neutralized quotations:** banned phrases quoted in Critic explanations or in third-party
  text (axe help, cluster titles) are replaced with "[wording removed]". The gate still scans
  every string.
- **Final gate:** `assert_report_honest` runs over every string in the report, code-written
  text included. If an AI-written report fails it, the template report is published instead
  (`report.withheld` event). The template report is checked the same way, and a failure there is
  a bug.
- **Template report:** always available. It is used with no AI, on budget stops, with
  `--no-fix`, or when the Reporter's output can't be used. It carries the SPEC §10 banner when
  AI is unavailable.
- **Score (`agents/scoring.py`):** per audited page, 100 minus weights for each distinct
  deterministic (source, rule) found: critical 15, serious 8, moderate 4, minor 1; ×0.5 for
  candidates, ×0.25 for best practices. Vision and judgment findings aren't scored, so the
  before and after scores measure the same things.

### Public failure text: codes, never exception text (first commit) _(M5, 2026-12-02/03)_
- Every failure a share-link reader can see is a stable `code` plus a plain `message` from
  `core/failures.py`: `describe_failure` (scan), `describe_tool_error` (tools, page loads,
  verification, re-audit: `url_rejected`, `page_timeout`, `browser_error`, `network_error`,
  `internal`) and `describe_llm_error` (`llm_unavailable`, `quota_exhausted`, `invalid_output`,
  `budget_exceeded`, `cassette_miss`). The exception itself is logged server-side only.
- Events changed: `tool.failed`, `page.not_audited`, `agent.failed`, `ai.unavailable`,
  `llm.unavailable`, `llm.invalid_output` (+ `fields`: schema paths only),
  `report.withheld` and `audit.final.errors[]` now carry `{code, message}`;
  `provider.exhausted` drops the provider's text for `code: daily_quota`. The same applies to
  the share-readable fields built from them (verification and cluster reasons, report notes,
  page reasons). Budget text ("scan tokens budget exceeded (x of y)") is app-written and stays.
- `core/events.EVENT_TYPES` registers every type; tests run with `events.STRICT`.
  `tests/test_event_leaks.py` runs 13 scenarios that inject a fake traceback with a secret at
  every failure site and checks events, share-readable data, type coverage (every registered
  type must be emitted by some scenario) and that the details reach the server log.
- CLI output loses the raw exception text in these places; it is in the log (stderr) instead.

## 5. LLM routing, quotas and budgets

- **Decision:** a LiteLLM Router with Gemini Flash-Lite as primary and Groq / OpenRouter
  fallbacks, separate text and vision chains, our own token/request ledger, per-provider
  daily-quota tracking, a request budget per scan (`MAX_LLM_REQUESTS_PER_SCAN`, 40), and
  cassettes recorded inside `RoutedLLM` so tests and evals replay without keys.
- **Alternatives considered:** one provider; HTTP-level cassettes (vcrpy); CrewAI's usage
  metrics (all zeros for a custom LLM); stopping all AI on the first daily-quota error.
- **Why:** the budget is $0. Free tiers return 503s and run out daily, so a scan must keep
  going on the next live model and finish deterministically when none is left.
- **What we'd change:** quota exhaustion is in memory, so each CLI run starts clean and can
  send one request to an exhausted provider; the request budget can't see LiteLLM's internal
  HTTP retries (real runs use `LLM_NUM_RETRIES=0`); the decline retry has never fired in an
  eval, so whether it helps is unproven.

### Providers _(M2, 2026-12-01)_
Cerebras is replaced by **OpenRouter** (`openrouter/<model>`, `OPENROUTER_API_KEY`) as the second
fallback, because those are the keys available. The provider list stays env-driven.

### LLM layer (`janus/llm/`) _(M2, 2026-12-01)_
- **Router groups are `"<family>|<model>"`** for families `text` and `vision`. Each family has
  its own ordered fallback chain, so a text-only fallback (e.g. a Groq Llama model) never
  receives images. Vision fallbacks default to the entries LiteLLM's catalog marks as
  vision-capable. OpenRouter models are often not in that catalog, so list them explicitly in
  `LLM_VISION_FALLBACK_MODELS`.
- **Retries:** a per-error-type `RetryPolicy`. Rate-limit, timeout and 5xx errors are retried;
  auth, bad-request, not-found and content-policy errors go straight to the next provider.
- **JSON output:** `response_format={"type": "json_object"}` with `drop_params=True`, plus the
  JSON Schema in the prompt (`json_instructions`). Strict `json_schema` mode is not portable
  across Gemini/Groq/OpenRouter. Pydantic does the real validation, with an optional
  `context=` for validators that check IDs against evidence.
- **Failure handling:** any `openai.APIError` (the base of LiteLLM's exceptions) or
  `RouterRateLimitError` after the fallbacks counts as "all providers failed" and raises
  `LLMUnavailableError`, which the flow degrades on. Other exceptions are bugs and propagate.
- **Fallback detection:** `_hidden_params["litellm_model_name"]` gives the deployment that
  actually served the call. `llm.fallback` is emitted when it isn't the family's primary.
- **Cassettes live inside `RoutedLLM`, not at the HTTP level** (no vcrpy dependency; works the
  same for every provider). Keys hash the normalized request: the scan origin, UUIDs,
  timestamps and inline images are masked. Replays still count tokens, so budgets behave the
  same in tests. `LLM_CASSETTE_DIR` defaults to `<repo>/evals/cassettes`; compose mounts
  `./evals` at `/evals`.
- **Compose sets `LITELLM_LOCAL_MODEL_COST_MAP=true`**, so importing LiteLLM doesn't fetch the
  cost map from GitHub.
- **Dev note:** when checking tools inside `docker compose run`, redirect each tool's output to
  a file and echo its own `$?`. `tool | tail; echo $?` reports `tail`'s exit code, and that hid
  pyright errors in the first commit of the LLM layer (fixed in the following commit).

### Pre-run safeguards (before the first real LLM runs) _(M2, 2026-12-01)_
- **`cli llm-check [--only TEXT]`** sends a 1-token request to each configured model (text and
  vision) directly: no Router, no retries, no fallbacks. It reports OK/fail, the served model,
  tokens, and whether the pinned LiteLLM catalog knows the model. Unknown models still work;
  only vision detection and cost lookups depend on the catalog.
- **Daily quotas:** `llm/quota.py` classifies daily-quota errors (RPD/TPD, "per day",
  OpenRouter `free-models-per-day`). A process-wide LiteLLM callback (`QuotaWatcher`) sees
  every failed deployment attempt, including a primary's failure that a fallback hid. Once any
  configured model is out of daily quota, `RoutedLLM` raises `QuotaExhaustedError` (a kind of
  `LLMUnavailableError`) before sending anything else. The scan finishes deterministically,
  and `cli scan` exits with code 3 and a STOPPED message. LiteLLM keeps one callback per class,
  so the watcher is a module singleton.
- **Vision crops are at least 32 px per side** (`VISION_MIN_IMAGE_PX`), via upscaling or white
  padding. Groq rejects images under 32 px, so a small icon would have failed every vision call.
- **Model settings are whitespace-stripped** (a leading space in `.env` broke the vision model).
- **Tests scrub the environment:** compose injects the developer's `.env`, so `conftest.py`
  deletes every Settings variable and `*_API_KEY` before tests run. Tests never see real keys
  or the real model list.
- **First smoke results (2026-12-02):** gemini-3.8-flash returned 503 "high demand" on text
  (vision passed earlier); groq gpt-oss-120b and qwen3.8-27b (vision) passed;
  openrouter nemotron-3.5-super-vl:free passed for text and vision. It isn't in LiteLLM's
  catalog, so it is listed explicitly in `LLM_VISION_FALLBACK_MODELS`. Gemini 3.x rejects
  sampling params, but we never send temperature/top_p/top_k, so no change was needed.

### Daily quotas are tracked per provider _(pre-M3 fixes, 2026-12-02)_
- **Daily quotas are tracked per provider; the scan continues on the remaining models.**
  - **What changed:** a daily-quota error (RPD/TPD, `free-models-per-day`) used to stop all
    LLM use. Now it marks that provider exhausted until its next daily reset.
  - **Reset times:** midnight in `LLM_QUOTA_RESET_ZONES`. Gemini uses America/Los_Angeles;
    OpenRouter uses UTC; any other provider uses `LLM_QUOTA_RESET_DEFAULT_ZONE` (UTC). Groq's
    reset time isn't documented, so UTC is an assumption.
  - **Event:** `provider.exhausted` is emitted once per scan, with the redacted provider
    message, the reset time, and the models still live per chain.
  - **Routing:** RoutedLLM sends each call to the first live model of its chain, with
    per-request `fallbacks` limited to the live models. LiteLLM 1.105.3 runs
    `CustomLogger.async_pre_call_check` before every request the Router sends, retries
    included. `QuotaWatcher` uses that hook to raise `RateLimitError` for an exhausted
    provider, so LiteLLM's own retries of a daily 429 never reach that provider again. The test
    with a real Router confirms one request reaches the provider.
  - **When the scan stops:** only when every model of the requested chain (text or vision) is
    exhausted. `QuotaExhaustedError` then stops LLM use for the scan and the CLI exits 3. If
    only the vision chain is exhausted, the whole scan still stops.
  - **Persistence:** the record is in memory and process-wide. The arq worker keeps it across
    scans; each CLI run starts clean, so the first request of a run can still hit an exhausted
    provider once.

### Provider error text _(pre-M3 fixes, 2026-12-02)_
- **Provider error text** is kept in full, redacted (configured key values, key-like strings,
  `?key=` URL parameters) and capped at `LLM_ERROR_MAX_CHARS` (1000). Before this, only the first
  line (`geminiException - {`) was kept.

### One retry on the next model for declined fixable issues _(pre-M7 polish, 2026-12-07)_
- **When:** an issue with **no attempt yet** is declined by the Fix Author (`cannot_fix`, or left out of the reply), and its kinds include one in `fixability.RETRY_ON_DECLINE`.
- **What happens:** the issue gets **one** more Fix Author call on the next live model in the text chain (`RoutedLLM.complete(skip_primary=True)`, currently Groq `gpt-oss-120b`).
  - The prompt carries the first decline's reason.
  - It's a normal request: counted against `MAX_LLM_REQUESTS_PER_SCAN`, refused when no other provider is live (daily quota guard), `max_attempts=1`, and no validation retry.
  - A draft goes through the same validation and the Verifier. A second decline stays `needs_human`.
  - Rejected issues are never sent this way.
  - Event: `fix.retry {reason: "declined"}`.
- **The list:**
  - `html-has-lang`, `label`, `select-name`, `button-name`, `link-name`, `heading-order`, `focus_removed`.
  - A test requires each to have an `expect: verified` seed in `fixtures/expected.yaml` **that verified in the last full eval** (`evals/results/latest.json`).
  - `html-lang-valid` was dropped from the planned list because no fixture verifies it.
  - `region` was removed (owner decision, 2026-12-07): its only fixture seed, `f05-no-main-region`, never verifies (it ends `needs_human`), so a retry there would most likely spend a request for nothing.
- **Eval:** `summary.decline_retries` counts retries and verified outcomes per kind. In the 2026-12-07 full eval **no decline retry fired at all**, so the whole set is unproven: no kind has evidence yet that the retry helps. The prod Deque case would have retried `html-has-lang`. Removing `region` changed no eval result (replay before and after identical).

## 6. API, queue, data and safety

- **Decision:** FastAPI + an arq worker. SSRF is checked at the API, again in the worker,
  and inside the browser (context routing, redirect hops, server address audit). Rate limits
  are a Redis sliding log that fails closed; a 24 h URL cache; a queue depth cap. Jobs are
  never retried. Live progress is an SSE tail of `scan_events` in Postgres. Owner-or-share-slug
  access is enforced in code; RLS gives `anon` no table access.
- **Alternatives considered:** sse-starlette, slowapi, supabase-py (small hand-written modules
  instead); RLS for share links (RLS can't see a slug in a URL); retrying failed jobs.
- **Why:** the app is public and anonymous, so abuse and SSRF are the main risks, and every
  scan spends free LLM quota, so a retried job would spend it twice.
- **What we'd change:** DNS rebinding between our resolution and Chromium's is a residual
  SSRF risk; `--host-resolver-rules` pinning or an egress proxy would close it.

### SSRF and Playwright routing; dev allowlist _(M1, 2026-12-01)_
- **SSRF + Playwright routing.** Playwright's route handler is called only for the *first* URL of a
  redirect chain, does not see service-worker requests, and `page.route` misses a popup's first
  request. Mitigations: context-level `route`, `service_workers="block"`, `route_web_socket` abort,
  main-document redirect chain pre-resolved hop by hop with httpx, and every response's
  `server_addr()` audited. Residual risk: DNS rebinding between our resolution and Chromium's —
  candidate hardening is `--host-resolver-rules` pinning or an egress proxy (Milestone 4/7).
- **Dev/test SSRF allowlist.** SPEC allows ports 80/443 only, which blocks local fixture servers.
  `SSRF_DEV_ALLOW_HOSTS` (empty by default) exempts named hosts; set only by tests and compose dev.

### RLS and share links _(M1, 2026-12-01)_
- **RLS + share links.** RLS cannot see a slug carried in a URL, so `anon` gets no table access;
  the API (service role) enforces owner/slug access. Owners can select their own rows directly.

### robots.txt, registrable domain, SSRF IP policy _(M1, 2026-12-01)_
- **robots.txt.** Own RFC 9309 matcher (`tools/robots.py`) instead of `urllib.robotparser`,
  which lacks `*`/`$` wildcards. Exact product-token group match (`janusbot`), longest match
  wins, Allow wins ties, 4xx = allow all, 5xx/unreachable = disallow all.
- **robots.txt before the first request** _(2026-12-07)_. The crawler used to load the start
  page, then read robots.txt, so a disallowed start page was fetched once (not audited).
  Now `safe_get(check_hop=...)` runs a robots check on every validated hop before requesting
  it (robots.txt cached per origin, so a redirect to another host reads that host's file); a
  disallowed start or redirect target ends the crawl with no pages selected and no request to
  it. Alternative considered: resolve redirects first, then check — rejected, it still
  requests the disallowed target.
- **Each page follows its own host's robots.txt** _(2026-12-07)_. Discovered pages used to be
  checked against the start host's file, so `shop.example.com` pages were judged by
  `www.example.com`'s rules. Now every discovered same-site page is checked against the file
  for its own origin (scheme, host and port, per RFC 9309). The extra files are read
  concurrently after discovery, capped by `CRAWL_MAX_ROBOTS_ORIGINS` (default 5, start host
  included) so a page linking dozens of subdomains can't turn into dozens of fetches; pages
  on hosts past the cap are skipped as `robots_unchecked`, never crawled unchecked.
  Alternatives: no cap (unbounded fetches); treat uncapped hosts as allowed (would break the
  opt-out).
- **Registrable domain.** tldextract with `include_psl_private_domains=True` so
  `alice.github.io` and `bob.github.io` are different sites; bundled PSL snapshot only.
- **SSRF IP policy.** `ipaddress.is_global` semantics: all of 6to4 (`2002::/16`) and Teredo
  (`2001::/32`) are rejected, not just the embedded-private forms. Conservative by design.

### Postgres event sink (`core/db.py`) _(M2, 2026-12-01)_
- **asyncpg** (approved). `create_pool` takes `statement_cache_size=DB_STATEMENT_CACHE_SIZE`,
  which defaults to **0**: Supabase's transaction pooler (pgbouncer) can't keep prepared
  statements across transactions. Use the pooler connection string as `DATABASE_URL`.
- **The scans row is inserted first** (`create_scan`, with a random URL-safe `share_slug`),
  because `scan_events.scan_id` is a foreign key. `finish_scan` sets status (completed, partial
  or failed), tokens_used, cost_estimate_usd and finished_at.
- **A failed event insert is logged and counted, never raised.** Losing one progress row must
  not fail a good scan.
- **The CLI uses Postgres only when `DATABASE_URL` is set** (stderr progress always, unless
  `--quiet`); `fanout_sink` combines the two. The worker (Milestone 4) will reuse
  `create_scan`, `PostgresEventSink` and `finish_scan`.
- **Tests:** a compose `test-db` service (profile `db`, postgres:16-alpine, data on tmpfs) runs
  the Supabase auth stub and all migrations at init. `pytest -m db` is skipped unless
  `TEST_DATABASE_URL` is set.

### Migrations (`supabase/migrations/0002_m4_persistence.sql`, `scripts/apply_migrations.sh`) _(M4, 2026-12-02)_
- `migrate` compose service (profile `tools`, `postgres:17` = Supabase's server major) applies
  each migration file once, in its own transaction, and records it in
  `janus_meta.schema_migrations` (not in `public`, so PostgREST does not expose it). Idempotent.
- Applied 0001 + 0002 to the Supabase project on 2026-12-02. The project had no tables before,
  so nothing was converted or lost.
- 0002 keys persisted rows by the flow's own ids (`ref`: cluster `c3`, proposal `c3-a1`) with
  unique constraints, so every write is an idempotent upsert. The full Pydantic models are kept
  in `detail`/`edits`/`checks`; the SPEC §7 columns stay as the queryable summary.
- Schema fixes against the M3 models: `issue_clusters.wcag_sc` text → `text[]` (several SCs, or
  none for best practice); `fix_proposals.patch_type` check `aria_attr` → `attr` (the Fix
  Author's type); verifications keep every evidence path (`evidence` jsonb), `evidence_url`
  is the first one.
- New scan columns: `normalized_url` (24h cache key, NOT NULL; backfilled from `start_url`),
  `started_at`, `heartbeat_at` (worker liveness).
- Upgrade tested against rows in the 0001 shape (CLI test rows): pages get `page_index`, a
  single SC becomes a one-element array, `aria_attr` proposals become `attr`.

### Persistence during the scan (`core/persist.py`, `scan_runner.py`) _(M4, 2026-12-02)_
- `ScanFlow._step` calls `deps.recorder.sync(state, step)` after every step (plan … honesty_check,
  each verify round included), and `run_persisted_scan` syncs once more at the end. Each sync is
  one transaction that upserts the whole snapshot: pages, clusters (and deletes clusters that
  were merged away since the last sync), proposals + verifications, report, scores, tokens.
- Recorder failures are logged and emitted as `persist.failed`, never fatal (same rule as the
  scan_events sink). The final sync repairs anything missed in between.
- Cluster status: verified → `fixed_verified`; needs_human/rejected → `needs_human`; selected
  but not fixed → `not_attempted`; not selected → `open`. `axe_violation_count` = failed axe WCAG
  rules on the page (best-practice/candidate findings excluded). Proposal before/after HTML is
  what the Verifier applied when it ran, otherwise the first proposed edit.
- CLI (`cli scan` with `DATABASE_URL`) and the worker share `run_persisted_scan`. Evals and
  tests without a database use `NullRecorder`.

### Evidence screenshots → Supabase Storage (`core/storage.py`, `core/retention.py`) _(M4, 2026-12-02)_
- Private bucket `evidence` (created by `SupabaseStorage.ensure_bucket` at worker startup;
  idempotent). Objects are `<scan_id>/<file>.png`, uploaded with `x-upsert` after each verify
  round by the recorder; rows store object paths, the API signs them on read (one batch
  `POST /object/sign/{bucket}` per request, TTL `EVIDENCE_SIGNED_URL_TTL_S`).
- Round trip checked against the project on 2026-12-02: create bucket (second call reports it
  exists), upload, batch sign (a missing object maps to None), fetch the signed URL (200), public
  URL refused (400), list, delete.
- Retention: a daily worker cron deletes anonymous, non-example scans' objects older than
  `EVIDENCE_RETENTION_DAYS_ANON` (7) by listing each scan's prefix, then clears the rows'
  `evidence`/`evidence_url`. Signed-in users' evidence is kept.
- Without `SUPABASE_URL` (CLI, tests) nothing is uploaded and the files stay in `EVIDENCE_DIR`.

### API: scans, access, safety (`routes/`, `core/repo.py`, `core/ratelimit.py`) _(M4, 2026-12-02)_
- **Access.** A scan is readable by its signed-in owner (bearer token) or with its share slug
  (`?slug=` for EventSource, or `X-Share-Slug`); compared in constant time. Anything else is the
  same 404 as a missing scan. The API uses the service role, so these checks are in code.
- **POST order:** auth → SSRF (`validate_url`; the worker validates again) → page budget
  (anon 5, signed in 15; larger requests are capped, not refused) → 24 h cache → rate limit →
  queue depth → insert + enqueue (`_job_id = scan_id`, so a job is never queued twice).
  Failures after the rate-limit check refund the request's entry. An enqueue failure marks
  the row `failed` ("could not be queued").
- **Cache.** Key = the URL as normalized by `validate_url` (lowercase host, default port and
  fragment dropped; query kept). Reused if queued/running/completed/partial, newer than
  `SCAN_CACHE_HOURS`, covers the requested pages, and is anonymous or the caller's own: another
  user's scan is never handed out. A hit returns 200 `cached: true` and costs no rate limit.
- **Rate limits.** Redis sliding log per salted IP hash (`IP_HASH_SALT`) or per user id; 6
  commands per request (MULTI, 4 commands, EXEC; +2 when refused); refused requests are not
  counted; `Retry-After` = when the oldest counted scan leaves the window. Redis unavailable →
  503 (fails closed). Behind a proxy,
  `TRUSTED_PROXY_HOPS` picks the X-Forwarded-For entry the outermost trusted proxy added.
  Supabase anonymous sign-ins (`is_anonymous`) get anonymous limits.
- **Queue.** Global concurrency = worker `max_jobs` (`WORKER_MAX_JOBS`, default 1; SPEC allows
  up to 2). `MAX_QUEUE_DEPTH` (20) queued scans → 503 `queue_full`. Position and
  `estimated_start_seconds` come from Postgres (no Redis commands): scans ahead fill the worker
  slots at the median recent scan duration (default `MAX_SCAN_SECONDS`), running scans need
  their remaining time, plus one poll interval.
- `error` on a scan is shown to anyone who can read it; the worker stores plain messages.

### Worker (`janus/worker.py`) _(M4, 2026-12-02)_
- `arq janus.worker.WorkerSettings`; options built by `worker_options(settings)` (also used by
  tests). Job id = scan id. `max_jobs = WORKER_MAX_JOBS` (1), `job_timeout = MAX_SCAN_SECONDS +
  JOB_TIMEOUT_GRACE_S`, `keep_result` 60 s, `health_check_interval` 3600 s.
- **Never retried** (each run spends LLM quota): `retry_jobs=False`, so a cancelled job
  (timeout, SIGTERM) is failed, not re-queued; the runner marks the row failed in a shielded
  write before the cancellation propagates. If the process dies outright, arq hands the job out
  again once its in-progress lock expires (`job_try` 2, hence `max_tries=2`): that try only
  marks the scan failed ("worker restarted"), emitting `scan.failed` once.
- **Claim:** `queued → running` in one UPDATE; a row that is not queued is skipped (duplicate
  delivery). Heartbeat every `WORKER_HEARTBEAT_S` (30 s) into `scans.heartbeat_at`.
- **Startup reconciler:** `running` scans with a heartbeat older than 3× the interval are failed
  ("worker stopped responding"); `queued` scans whose arq job is missing are re-enqueued
  (Redis data loss, e.g. in-container Redis on restart).
- **Event ordering:** `PostgresEventSink` serializes inserts per process, so ids commit in
  order and the SSE `id > cursor` tail cannot skip a late-committing row.
- **Failures are a code plus a plain message** (`janus/core/failures.py`, pre-merge fix): the
  `scan.failed` payload is `{code, message}` and the scan row's `error` is the same message.
  Codes: `url_rejected` ("The URL cannot be scanned: <SSRF reason>"), `internal`, `stopped`,
  `worker_restarted`, `worker_unresponsive`. `persist.failed` is `{stage, code:
  "persist_failed", message}`. Exception text, class names and tracebacks go to the server log
  only (`log.exception` in `flows/run.py`). A URL rejected inside the worker now also emits
  `scan.failed`. Test: `test_failed_scan_events_carry_a_code_and_plain_message` reads the SSE
  stream of a failing scan and checks for tracebacks, file paths and `*Error`/`*Exception`.
  Other progress events (page load errors, agent failures) still carry short exception
  summaries such as `TimeoutError: …`.
- Local evidence copies are deleted after the job when Storage is configured. Evidence
  retention runs daily at 03:17 (arq cron).

### SSE (`core/sse.py`, `routes/events.py`) _(M4, 2026-12-02)_
- `StreamingResponse` (no sse-starlette). Frames: `retry: 3000`, then `id/event: scan_event/data`
  per `scan_events` row, `: ping` every `SSE_HEARTBEAT_S` of silence, and finally
  `event: end` with the scan's status.
- Cursor = max(`Last-Event-ID`, `?since_id=`); reads `id > cursor` in batches of
  `SSE_BATCH_SIZE` (a full batch is re-read at once, otherwise wait `SSE_POLL_S`). No connection
  is held between polls.
- The stream closes on the scan's **final row status**, not on the `scan.finished` event: the
  worker writes the last results and the status just after that event, so `end` means the
  results are complete. One more read after the final status drains late rows.
- `SSE_MAX_SECONDS` (900) closes without `end`; EventSource reconnects with Last-Event-ID.
- Access is the same owner-or-slug rule; EventSource cannot send headers, so the frontend uses
  `?slug=` (an owner's scan also has a slug).
- OpenAPI documents the frame data as `ScanEventOut`, so the frontend gets a generated type.

### Re-scan comparison (SPEC §2 stretch) _(2026-12-09)_
- **Decision:** a re-scan (`POST /api/scans` with `rescan_of`) repeats a finished scan of the
  same URL the caller can read, and `GET /api/scans/{id}/compare?with=` compares two finished
  scans of the same URL, matched by code with no AI calls. Owner's choices: the re-scan
  audits the earlier scan's pages; anyone who can read both scans (owner or share slugs) can
  compare them; AI-influenced findings are shown apart from the totals.
- **Findings are stored one by one** (`public.findings`, migration 0004), because the stored
  clusters are made by the Triage Lead and their titles and grouping change between runs.
  Matching key: normalized page URL, source and rule/kind, then element selector. When a scan
  listed only some elements (axe truncates) or none (a missing landmark), the elements are
  compared by count (`count_only`). An element whose selector changed reads as one no longer
  detected and one new.
- **Only pages audited in both scans are compared;** the others are listed, so a page the
  later scan couldn't load never reads as "no longer detected".
- **Kept out of the totals (`may_differ`):** vision findings, specialist judgments, and
  candidate findings (a specialist may dismiss a candidate in one run and not in the other).
  A fixture page scanned twice (replayed AI) gives 0 new and 0 no-longer-detected checked
  findings (`test_rescan_of_an_unchanged_page_finds_the_same_checked_findings`).
- **Wording:** a missing finding is "no longer detected" (the site changed), never "fixed":
  Janus's fixes are proposals and are never assumed to be applied.
- **Re-scan pages:** the earlier scan's audited pages that the new crawl finds again, so
  robots.txt, the site boundary and SSRF checks still apply (`revisit_plan`;
  `plan_origin = "previous_scan"`; no Crawl Planner request). If none is found, the scan plans
  as usual. A re-scan skips the 24 h cache (a fresh look is the point) but not the rate limit;
  its page budget defaults to the earlier scan's.
- **Older scans** can't be compared: `scans.findings_recorded` (set by the snapshot) tells a
  clean scan from one made before findings were stored, and the API answers
  `scan_predates_comparison` instead of guessing from clusters.
- **Web (PR 2):** a finished scan shows "Scan again". The new scan's URL carries the earlier
  scan's share code (`earlier_slug`), so its "Compare with the earlier scan" link works for a
  visitor holding only links. The link goes to `/scan/{later}/compare?with=&slug=&with_slug=`,
  and the dashboard links each re-scan the same way (owner token, no codes). The compare page
  shows both "as found" scores, the three groups with their elements, the AI-influenced
  findings in a collapsed section outside the totals, and the pages not compared. It says the
  suggested fixes are not applied, so a change means the site changed. axe-clean in both
  themes (`test_rescan_and_compare`).
- **Alternatives rejected:** matching clusters by title or WCAG criterion (unstable between
  runs); comparing scores only (hides what changed); asking an AI to match findings (costs
  requests and can't be checked).
- **What we'd change:** selector matching misses elements whose generated selectors shift when
  the page changes around them; a content-based element fingerprint would do better.

### Report PDF export (SPEC §2 stretch) _(2026-12-17)_
- **Decision:** `GET /api/scans/{id}/report.pdf` prints the inspector's file to a tagged PDF
  with the Chromium the image already ships (Playwright `page.pdf(tagged=True,
  outline=True)`); no new dependency. Owner's conditions: a server PDF (the web button uses
  it), cached per finished scan, kept off the hot path, rate-limited, same access as the
  report, no outside requests, and the honesty sections intact. Report only, no fix diffs
  (owner's choice).
- **Print page** (`janus/report_print.py`): built by code from the stored Report with
  `html.escape` (no template engine), mirroring the web copy deck (FILE/STAMPS/OFFICE in
  `lib/copy/inspection.ts`): cover sheet with the case number, the Certificate of Occupancy
  stamped "Withheld — pending human inspection", narrative, violations, corrections that held
  with their before/after screenshots (data: URIs, alt text naming the issue), next steps,
  rooms, §4 "What automated testing cannot tell you", the honesty check and the disclaimer.
  No `text-transform` (Chromium prints the transformed glyphs, so capitals reached the
  bookmarks and screen readers) and no `<figure>` (Chromium tags it as a second Figure
  without /Alt); both found by the PDF tests.
- **No network:** JavaScript off, offline context, service workers blocked, and a catch-all
  route that aborts and counts any request (`tools/pdf.py`); our page makes none
  (`test_outside_requests_are_refused` shows a page that tries is refused).
- **Where it renders:** in the API process, not the worker. The worker has one job slot, so a
  PDF would wait behind a scan for up to MAX_SCAN_SECONDS, and a second worker container would
  cost memory on the 6 GB VM. Chromium is a child process, so the API's event loop keeps
  serving; a Redis lock (SET NX PX, compare-and-delete release) allows one render at a time
  across all API processes; a request waits up to `PDF_LOCK_WAIT_S` (10) and then gets
  `503 pdf_busy` with Retry-After; a render past `PDF_RENDER_TIMEOUT_S` (30) gets
  `503 pdf_failed`. `--disable-dev-shm-usage` because the prod api container keeps Docker's
  64 MB /dev/shm. Measured on the dev PC (2026-12-17, a 3-page fixture report with two
  screenshots, while the test suite was running): 1.4–2.8 s per render (the first is the
  slowest), container memory peak about 224 MB from a 58 MB baseline, well inside the api
  container's 1 GB limit. Not measured on the VM yet.
- **Cache:** `<scan_id>/report-<digest>.pdf` in the private evidence bucket; the digest covers
  the report body, the cover-sheet fields and `PRINT_VERSION` (bump it when the layout
  changes), so a changed report renders again and the older file is deleted. Anonymous
  scans' PDFs share the scan prefix, so evidence retention removes them together with the
  screenshots (the next request renders again, without the purged screenshots, and says so).
  Retention only looks at scans that have screenshots, so the PDF of an anonymous scan without
  any is kept, like its report row (about 87 KB for the fixture report). A broken bucket is a cache miss,
  never an error.
- **Rate limit:** a fresh render counts against the same per-visitor / per-account hourly
  limit as new scans (owner's "count it against the existing limits"); a cached copy is
  free; a busy, failed or no-Chromium render is refunded. Only finished scans with a report:
  otherwise `409 report_not_ready` (queued/running) or `409 report_unavailable` (failed, or no
  report row).
- **Verified tagging** (`tests/test_pdf.py`, a small reader of Chromium's uncompressed
  catalog/outline/structure objects, no PDF library): /StructTreeRoot and /MarkInfo
  Marked true, /Lang (en), /DisplayDocTitle with the document title, the outline equals the
  page's headings, H1–H3 structure elements in reading order, /Alt on each screenshot equal to
  its alt text. Banned phrases and the web's approve/certify patterns are checked over the
  print page's text (`tests/test_report_print.py`; the disclaimer's "doesn't certify
  conformance" is a listed exception, like the web test's).
- **Web:** "Download the file as PDF" above the inspector's file (owner token or share slug,
  blob download named like the API's file); stays focusable while preparing (aria-disabled),
  speaks through role=status, shows the API's message in role=alert. A print stylesheet
  (light palette, no site chrome, tabs or buttons) makes browser print a decent fallback;
  e2e `test_report_pdf_download` checks both.
- **Alternatives rejected:** browser print only (the result depends on the browser: Chrome
  tags its PDFs, Firefox and Safari mostly don't); a PDF library such as WeasyPrint or
  ReportLab (a new dependency, and untagged or weaker tagging than Chromium's); rendering the
  Next.js page in the API's Chromium (a request out to Vercel and its fonts, which the
  no-network rule forbids); rendering in the worker (waits behind scans).
- **What we'd change:** fonts are the image's system fonts (Liberation/DejaVu), not the web
  app's Archivo and Plex Mono; bundling the font files would match the screen. Chromium maps
  `<section>` and `<dl>` to NonStruct, so a PDF/UA validator would still ask for richer tags.

## 7. Hosting: Oracle VM, Vercel, Supabase

- **Decision:** the backend (Caddy, api, worker, Redis) runs on one Oracle Cloud Always Free
  Ampere A1 VM via `compose.prod.yml`; the frontend on Vercel; a separate Supabase project
  for prod; Redis in a container on the VM instead of Upstash. `APP_ENV=production` refuses
  unsafe settings.
- **Alternatives considered:** Hugging Face Spaces, Koyeb, Render, Google Cloud Run (table
  below); Upstash Redis.
- **Why:** Janus needs ~2 GB for Chromium, the api and an always-on worker. Free PaaS tiers
  were too small, slept, or blocked Postgres ports; the A1 VM never sleeps. Redis on the VM
  has no command quota, so the worker polls every 0.5 s instead of every 15 s.
- **What we'd change:** the VM is a single point of failure, and Oracle may reclaim idle
  Always Free instances (section 8). A restart loses queued jobs and rate-limit windows
  (the reconciler re-enqueues queued scans; rate limits reset).

### Cloud setup checks (2026-12-02) _(M4, 2026-12-02)_
- **Supabase Postgres** via the **session pooler** (`aws-0-<region>.pooler.supabase.com:5432`,
  user `postgres.<ref>`), server 17.12, `max_connections` 60. The direct `db.<ref>` host is
  IPv6-only on the free tier and unreachable from Docker Desktop on Windows.
- **Session pooler client limit: 15** (`pool_size`), confirmed by opening connections until the
  pooler refused (`EMAXCONNSESSION max clients reached in session mode`). Budget: API pool 4 +
  worker pool 3 = 7 in compose, leaving 8 for `cli scan`, the `migrate` service and manual
  checks. Tests never use Supabase (they use the local `test-db`).
- **Upstash** over TLS (`rediss://`): PING OK. Only for deployed environments.
- **Supabase JWT**: the project's JWKS (`/auth/v1/.well-known/jwks.json`) serves an ES256 key,
  so new sessions are signed with asymmetric keys. The legacy HS256 secret is also configured and
  still verified as a fallback (tokens issued before the switch).
- **Storage spike**: the `sb_secret_…` key works with only the `apikey` header
  (`GET /storage/v1/bucket` → 200), so no service_role JWT is needed.

### Day 6 option: Redis inside the backend container instead of Upstash _(M4, 2026-12-02)_
- Pros: no command cap and no polling cost (poll at 0.5 s); no network hop per command; no TLS or
  credentials to manage; one fewer external service.
- Cons:
  - State is in memory only. A container restart loses queued jobs and rate-limit windows. The
    worker's startup reconciler re-enqueues `queued` scans from Postgres, so no scan is lost, but
    rate limits reset on restart.
  - ~10–30 MB of RAM on a host where Chromium already needs ~1 GB.
  - API and worker must run in that same container (honcho or a shell script), so it supports a
    single instance only. Scaling out later means moving back to a managed Redis.
- Decide on Day 6 with the chosen host's RAM and restart behaviour.

### Backend host: Oracle Cloud Always Free A1 VM (owner's choice) _(M6, 2026-12-03)_
Free tiers checked 2026-12-03 on the providers' own pages. Janus needs about 2 GB for api,
worker, Chromium (~1 GB per scan) and Redis.

| Host | Finding |
|---|---|
| Hugging Face Spaces (Docker) | Docker and Gradio Spaces on cpu-basic need PRO ($9/mo; free accounts get HTTP 402). cpu-basic is 2 vCPU / 16 GB and pauses after 48 h idle. **Outbound traffic is limited to ports 80, 443 and 8080**, which blocks Supabase Postgres (5432/6543) and Upstash (6379). Ruled out. |
| Koyeb | One free instance per org: 512 MB / 0.1 vCPU, scales to zero after 1 h, no worker services, no volumes; card required ($29 hold). Smallest 2 GB instance: `eco-medium`, $10.71/mo. |
| Render | Free web services: 512 MB / 0.1 CPU, spin down after 15 min (~1 min wake), no workers or disks. 2 GB: $25/mo. |
| Oracle Always Free | Ampere A1 arm64 VM. Docs say 4 OCPU / 24 GB; 2026 reports say the allowance was cut to 2 / 12. Never sleeps. Risks: idle reclaim (p95 CPU < 20% over 7 days, Always Free accounts only) and capacity errors. |
| Google Cloud Run | Free tier is request-scoped; an always-on arq worker needs paid min instances. Not compared further. |

- **Choice:** one A1 VM at **2 OCPU / 12 GB** (inside the reduced limit). It runs `compose.prod.yml`: Caddy (automatic HTTPS on a DuckDNS subdomain), api, worker, Redis.
  - Correction (2026-12-07): the VM was created at **1 OCPU / 6 GB**, the shape DEPLOY.md §1.5 offers first (up to 2 / 12 is allowed). The idle-reclaim entry's memory figure (about 4.6 of 5.8 GiB available) is from this VM. DEPLOY.md now says 1 / 6.
- **Images:** built on the VM (native arm64; no registry, no CI minutes).
- **PAYG vs staying Always Free:** left to the owner (trade-offs in `docs/DEPLOY.md` §1.2).
- **Frontend:** Vercel.
- **Database and auth:** a separate Supabase project (`janus-prod`). Reasons:
  - The dev scripts (`e2e_web.sh`, `seed_examples.sh`, `dod_m4.sh`) write test rows to the project in `.env`.
  - The session pooler's 15-client limit would otherwise be shared between the local stack and prod.

### Redis in a container on the VM, not Upstash _(M6, 2026-12-03)_
- Decided with the Day 6 option above. The VM has the RAM, so Redis gets its own compose service rather than sharing the api container. api and worker stay separate containers from one image.
- `ARQ_POLL_DELAY_S=0.5`: queue latency drops from up to 15 s to under 1 s, with no command quota.
- Redis runs without persistence, with `maxmemory 128mb` and `noeviction` (arq must not lose keys silently).
- A restart loses queued jobs and rate-limit windows. The worker's startup reconciler re-enqueues `queued` scans from Postgres, so no scan is lost; rate limits reset.
- Upstash stays supported (`REDIS_URL=rediss://…`, `ARQ_POLL_DELAY_S=15`) if the backend ever moves to a host without room for Redis.

### Production guard, health and keepalive _(M6, 2026-12-03)_
- **`APP_ENV=production`:** `assert_production_ready` runs when the app is created and when the worker settings load. The process refuses to start when any of these holds:
  - `SSRF_DEV_ALLOW_HOSTS` is set
  - `IP_HASH_SALT` is empty
  - `TRUSTED_PROXY_HOPS` is under 1
  - `CORS_ALLOWED_ORIGINS` is empty, `*`, or a local origin
  - `LLM_CASSETTE_MODE` is not off
  - `DATABASE_URL` or `REDIS_URL` is missing

  The error names the settings, never their values.
- **Worker health:** `WORKER_HEALTH_CHECK_S` (default 60) sets arq's `health_check_interval`; it was 3600. The prod healthcheck is `arq janus.worker.WorkerSettings --check`, which reads that key. With Redis on the VM this costs nothing. On Upstash, set it back to 3600: about 86K extra commands a month at 60 s.
- **`/healthz` reads `public.scans`** (`select exists (…)`) instead of `select 1`, so the daily keepalive is real database activity.
- **`.github/workflows/keepalive.yml`:** a daily 06:17 UTC GET of `https://$JANUS_HOST/healthz` that fails unless db and redis are `ok`. `JANUS_HOST` is a repository variable, not a secret. The workflow does nothing until it's set.
- **Quota exhaustion:** with every provider out of daily quota, a scan still finishes `completed`, with `ai_unavailable` and `quota_exhausted` set, baseline clusters and the deterministic report (new flow test). `partial` stays reserved for budget stops and pages that weren't audited.
- **Spoofed `X-Forwarded-For`:** an API test sends 4 anonymous scans with random left-hand entries and the same appended entry. The 4th still gets 429.

### Deploy files (Oracle VM) _(M6, 2026-12-03)_
- **`apps/api/Dockerfile` has two targets: `prod` and `dev`.** `dev` is the last stage, so it stays the default; compose also says `target: dev`. The shared base stage is instruction-for-instruction the old Dockerfile, so dev builds keep their cache.
  - `prod`: `uv sync --no-dev` (editable), copies only `janus/`, no fixtures, runs `uvicorn … --no-proxy-headers --workers 1`.
  - The prod venv stays root-owned and read-only for `pwuser`. `chown -R /opt/venv` would copy the 1.1 GB venv into another layer.
- **Base images publish `linux/arm64`** (checked with `docker manifest inspect`): `mcr.microsoft.com/playwright/python:v1.65.2-noble`, `caddy:2`, `redis:7-alpine`, `ghcr.io/astral-sh/uv:0.11.33`. Images are built on the VM.
- **`compose.prod.yml`:**

| Service | Setup |
|---|---|
| Caddy | ports 80/443(+udp) |
| api | pool 4, 1 GB, healthcheck GET `/healthz` |
| worker | pool 3, `shm_size` 1 GB, 4 GB, healthcheck `arq … --check` |
| Redis | no persistence, `maxmemory` 128 MB, `noeviction` |

  - `restart: unless-stopped` and log rotation on everything. Caddy waits for a healthy api.
  - Only Caddy publishes ports.
  - It deliberately doesn't share the dev `x-janus-env` anchor, which carries `SSRF_DEV_ALLOW_HOSTS`.
- **`deploy/Caddyfile`:**
  - Automatic HTTPS for `$JANUS_HOST` and a 64 KB request body cap.
  - Headers: HSTS, nosniff, `no-referrer`; the `Server` header is removed.
  - `flush_interval -1` so SSE events pass straight through.
  - 502/503/504 return the API's error shape (`unavailable`). No `encode`, since compression would buffer SSE.
  - Validated with `caddy validate`.
- **Scripts:**
  - `scripts/vm_bootstrap.sh` (idempotent): updates with automatic security reboots at 04:00 UTC, SSH keys only, fail2ban, 80/443 allowed before OCI's default REJECT, Docker from Docker's repository, 2 GB swap, DuckDNS cron with the token in a root-only file.
  - `scripts/deploy.sh [ref]`: checks that `.env.prod` is mode 600, builds, runs `up -d`, waits up to 120 s for `/healthz` to report db and redis ok. Rolling back is `deploy.sh <sha>`.
  - `scripts/prod_smoke.sh`: free checks of health, HTTP→HTTPS, 13 SSRF targets on the VM's network, CORS for the web origin vs. another origin, and a 404 with no stack trace. `--rate-limit` adds the spoofed-XFF check, which starts 3 real scans of example.com.
- **`.env.prod.example`:** every production variable, no values.

## 8. Idle-reclaim keepalive load

- **Decision:** an hourly systemd timer runs a low-priority CPU burst (15 minutes per hour)
  on the VM so it doesn't look idle to Oracle's reclaim rule.
- **Alternatives considered:** no load at all (the earlier stance); raising network or
  memory use instead; moving to Pay As You Go only.
- **Why:** Oracle may reclaim an Always Free instance whose CPU p95, network and memory are
  all under 20% over 7 days; moving CPU alone breaks the "all three" condition.
- **What we'd change:** this is a mitigation, not a guarantee: Oracle can change the rule or
  how it measures it. The owner reversed the earlier "no fake load" stance; the CPU spikes
  still have to be confirmed in the OCI console.

### Idle reclaim protection on the Oracle VM (2026-12-07) _(2026-12-07)_
- **Oracle's rule** (docs.oracle.com, Always Free Resources, "Reclamation of Idle Compute Instances"): Oracle may reclaim an instance that, over 7 days, has CPU 95th percentile under 20%, network under 20% and (A1 only) memory under 20%. The page gives no sample size for the percentile, doesn't say whether PAYG is exempt, and has no advice on avoiding reclaim or any rule against generating load.
- **Design:** all three conditions must hold, so moving one is enough. CPU is the only one worth moving: network can't sensibly be raised, and memory is already near 20% (about 4.6 of 5.8 GiB available), so it isn't relied on.
- **Decision:** an hourly systemd timer (`janus-keepalive-load`) runs one `sha256sum /dev/zero` per CPU for 15 minutes at `nice 19`, idle CPU/IO class, CPU weight 1, no network, 64 MB cap. 15 minutes (25% duty) rather than 10: with per-minute samples p95 is about 100%; with per-hour averages 10 minutes would land at about 19–20% (on the threshold) and 15 minutes at about 28%.
- **Reversal:** DEPLOY.md used to say Janus never generates CPU load to dodge reclaim. The owner chose to reverse that. It works around Oracle's capacity policy, so Oracle could change the rule or the measurement; it's a mitigation, not a guarantee.
- **Reversible:** `sudo bash scripts/vm_install_keepalive.sh --remove`. Installed by `vm_bootstrap.sh` and by the installer alone on an existing VM. Verification: OCI console CPU chart, DEPLOY.md §9.

## 9. Eval design and the grading change

- **Decision:** seeded fixture pages with `fixtures/expected.yaml` (every seeded issue, its
  expected fix outcome, negative controls and incidental findings). Metrics: detection recall
  and precision, fix-verified rate over all attempts and over verifiable attempts (target
  0.70), false-verify rate, honesty violations and expectation match. Smoke evals replay
  cassettes in CI behind a gate; full replays are published on `/how-it-works`.
- **Alternatives considered:** real-LLM evals in CI (quota and cost); grading only the
  all-attempts rate (alt text and judgments always need a human, so it can never reach 1).
- **Why:** quality has to be measured, and the measurement must not cost quota per commit.
- **What we'd change:** the fixtures were used while tuning prompts and validators and are
  not held out, so these numbers are not an independent test; a held-out set is the next
  step. `fix.same_as` raised expectation match from 0.897 to 0.966 with no model change,
  so both numbers are published. `f05-no-main-region` is still a real miss.

### Evals (`janus/evaluation.py`, `evals/run_evals.py`) _(M3, 2026-12-02)_
- `fixtures/expected.yaml` gives every seeded issue a `fix.expect` (verified / needs_human /
  not_attempted) with a reason. Fixture 07 adds two fix traps (a heading renumber that moves the
  problem; an icon link where aria-hidden is tempting).
- **Smoke (CI, cassettes; fixtures 01, 03, 04):** fix_verified_rate 0.625, false_verify_rate 0.0,
  honesty_violations 0, expectation_match 1.0, detection_recall 1.0.
- **All six recorded fixtures (replay):** fix_verified_rate 0.667 (8/12), false_verify_rate 0.0,
  honesty_violations 0, expectation_match 1.0, 47 requests replayed.
- The verified rate is below the SPEC's 0.70 target by design: alt-text and judgment fixes count
  as attempted but always end as `needs_human`.
- `fix_verified_rate_verifiable` (smoke 0.833, target 0.70) excludes both alt-text and specialist-judgment issues (`human_by_design`); the 0.70 target applies to this rate.

### Full evals (2026-12-03) _(M6, 2026-12-03)_
- **Precision:** `detection_precision` = correct findings / all findings on labelled fixture pages. A finding is one evidence item. It is correct when it matches a seeded issue or an `incidental` entry and no `must_not_flag` control.
  - `incidental` lists only real problems the fixture has besides its seeds, each with a reason. So far these are all the same seeded problem reported by a second tool: Vision `alt_missing` on `#no-alt`, the aria snapshot's heading skip and unnamed link on fixture 07, and its unnamed controls on fixture 08.
  - Two findings stay false positives: `label-content-name-mismatch` on `#help` ("?" vs "Help", an axe needs-review) and `ambiguous_link_text` on `#ok-link` ("Read our archive" is clear in context).
- **Name matching:** seeds, negatives and incidentals may name an accessible name, matched against the `(name: "…")` that aria findings carry. Before this, every `generic_link_text` finding on fixture 05 counted as a hit on the negative control for a different, descriptive link.
- **`--mini-site`:** adds the two-page mini-site (crawl planner included). It has no labels, so it counts for fixes, honesty and cost only.
- **Output fields:** `median_page_seconds`, per-page `requests_by_model`, `models`, `cassette_mode`.
- **Published result** (`evals/results/latest.json`, `--full --mini-site`, replayed from the recordings made the same day, 0 provider requests):

| Metric | Value |
|---|---|
| Detection recall | 1.0 |
| Detection precision | 0.923 |
| Fix-verified rate, all attempts | 0.643 |
| Fix-verified rate, verifiable attempts (target 0.70) | 0.818 |
| False verifies | 0.0 |
| Honesty violations | 0 |
| Expectation match | 0.828 |

- **The miss is fixture 05.** Flash-Lite twice proposed an html edit of `<html>`, which it was shown only as an opening tag. The whole Fix Author batch then failed validation, so all five issues went to needs-a-human, including `lang` and `<main>`, which are expected to verify. This is left visible as a known issue. A batch where one fix is invalid could keep its valid fixes, but that changes the LLM retry layer and is not in this milestone.
- **Latency:** in a replayed run, `median_page_seconds` measures the tools only. The real-model runs that recorded these took 25–62 s per fixture page.

### Full eval after per-draft validation; fixture 05 mismatches _(M6, 2026-12-03)_
- **Full eval after this change:**

| Metric | Value |
|---|---|
| Fix-verified rate, all attempts | 0.688 |
| Fix-verified rate, verifiable attempts | 0.846 |
| Expectation match | 0.897 |
| Precision | 0.923 |
| Recall | 1.0 |
| False verifies | 0 |
| Honesty violations | 0 |

- **Remaining fixture 05 mismatches:**
  - The `<main>` landmark issues need a human; they are expected to verify.
  - `f05-heading-skip` (the aria duplicate of the heading skip) is graded `not_attempted` but came out `verified`, because the Auditor clustered it with the axe finding this time. The expectation is left as written.
  - Correction (2026-12-07): it was the **Triage Lead's merge**, not the Auditor. The Auditor left both heading findings unclustered; the Triage Lead merged the aria cluster into the axe `heading-order` cluster ("both describe the skipped heading level"). See "Duplicate seeds graded by the finding they duplicate (`same_as`)" in this section for how the grading changed.

### Duplicate seeds graded by the finding they duplicate (`same_as`) _(pre-M7 polish, 2026-12-07)_
- **The clustering isn't the problem.** `f05-heading-skip` (aria `skipped_heading_level`) and `f05-no-main` (aria `no_main_landmark`) report the same problems as the axe seeds `f05-heading-skip-axe` and `f05-no-main-axe`. The Triage Lead correctly merges each pair into one issue.
- **The expectation was the problem.** `not_attempted` only holds when the two stay apart (`COVERED_BY_AXE`), so it depended on clustering.
- **Change:** `fix.same_as: <seed>`. A seed is ok when it ends as expected on its own, **or** when it landed in the very same remediation item as that seed and ended the same way. If the heading fix fails, both seeds fail.
- **This changes the score without any model improving.** `expectation_match` rises from 0.897 to 0.966 on the same replies; `expectation_match_without_same_as` keeps the old grading next to it. Recall, precision, fix rates, false verifies and honesty violations don't depend on it.
- `f05-no-main-region` (expected `verified`, `needs_human`) is a real miss and stays.

### Full eval, before and after (replay of the same day's recordings) _(pre-M7 polish, 2026-12-07)_
| Metric | Before | After |
|---|---|---|
| Detection recall | 1.0 | 1.0 |
| Detection precision | 0.923 | 0.923 |
| Fixes verified (all attempts) | 0.688 | 0.688 |
| Fixes verified (verifiable) | 0.846 | 0.846 |
| False verifies | 0 | 0 |
| Honesty violations | 0 | 0 |
| Expectation match, old grading | 0.897 | 0.897 |
| Expectation match, with `same_as` | n/a | 0.966 |

- **Re-recording:** cost 13 real requests (11 Fix Author, 1 Compliance Reporter, 1 Honesty Critic). The 13 superseded cassettes were removed. A pure replay reproduces the numbers.
- **Model behaviour** changed on fixture 08 (`<label for>`) and fixture 02 (tail tolerated); neither moved a headline number.

### Fixtures 09–17 and two keyboard-walk false positives they found _(2026-12-07)_
- **What.** Nine seeded pages toward the SPEC's ~20 (17 now): headings (no h1, empty spacer
  heading, h2→h5), alt text in context (redundant, image link, image button, wrong alt), a
  late-rendering form (fetch + a second render pass), a non-modal cookie banner, link purpose
  ("Read more" ×3, colour-only link, empty icon link), invalid language tags, autoplaying audio
  / marquee / uncaptioned video, table header markup, form-control labels. Skipped on purpose:
  a huge-page fixture (the owner's call; it would slow every tool test, and the edge-case
  hardening already measured one).
- **New seed field `review`.** axe can only report `video-caption` (always),
  `no-autoplay-audio` (the scan browser blocks autoplay, so the clip's duration may be unknown)
  and `form-field-multiple-labels` as *needs review*. The tool test accepts a violation or a
  needs-review result for those seeds; evals already counted needs-review findings as evidence.
- **Fix expectations follow the code as it is.** Rules with no entry in
  `fixability.AXE_FIXES` (`image-redundant-alt`, `marquee`, `no-autoplay-audio`,
  `td-headers-attr`, `scope-attr-valid`, `empty-table-header`, `label-title-only`,
  `form-field-multiple-labels`) are routed as "no automatic fix" without an AI call, so their
  seeds expect `not_attempted`. Adding fixes for them is a separate change. No new page has
  cassettes yet: the `verified` expectations are unproven until a full run records them, and
  `--full` in replay mode fails on these pages until then.
- **Keyboard walk fixes the fixtures exposed** (`tools/keyboard.py`):
  - A Tab that leaves focus on the element it was already on (a date input's day/month/year
    fields, `<video controls>`; their parts live in a closed shadow root) was read as a
    one-element cycle and reported as a **focus trap**, ending the walk. Up to 10 such Tabs now
    count as moving inside the control (`_MAX_INNER_TABS`); a control that keeps focus past
    that still goes to the cycle and Escape check, so a real one-element trap is still found.
  - Every radio after the first in a group was reported **unreachable** (Tab reaches one radio
    per group; arrow keys move between the rest). A radio is no longer reported when another
    radio of its group (same name, same form) was reached.
  - Both were false positives on ordinary sites, not just fixtures. Recorded cassettes are
    unaffected (the fixtures they cover have no date inputs, media or radio groups).
- **Known gap, not seeded:** a radio group whose question is plain text, not a fieldset
  legend (fixture 17, "Which day?"). No check finds it: each radio has a label, and axe has no
  grouping rule. It would need a new DOM check.

### Recording run for fixtures 09–17 _(2026-12-08)_
- **Cost:** three `record_missing` runs, about 94 requests counted by the eval runner (70 for
  all nine pages, 10 to re-record fixture 10, 14 to re-record 11 and 15), all Gemini 3.5
  Flash-Lite, no quota errors. Recordings no replay reads were deleted (a full replay logged
  every cassette it opened). Full replay of 17 fixtures + mini-site: 138 recordings.
- **Fixed before recording the final version:**
  - Fixture 10's wrong-alt image was never seen: the Vision Inspector takes at most
    `MAX_VISION_IMAGES_PER_PAGE` (3) images, flagged ones first, and two flagged images plus the
    redundant-alt image filled it. The wrong-alt image now comes first; it is detected.
  - Regression from the native-control keyboard fix: Tabs spent inside a control left gaps in
    `FocusStop.index` (1 → 7), and the Keyboard Navigator reported them as
    `illogical_focus_order` on fixtures 11 and 15. Those Tabs are no longer counted. Gaps from
    removed focus (fixture 06) are unchanged, so its recordings still replay.
- **Expectation changes:** `f10-image-link-no-name` now expects `needs_human` (the right fix is
  the Vision Inspector's alt on the image, and alt text always needs a person). Two incidentals:
  the Screen Reader Simulator's `heading_not_descriptive` on fixture 09's empty heading, and the
  Vision Inspector's `alt_missing` on fixture 10's image link.
- **Misses left as written** (the expected outcome is still the right one):
  - `f09-*` (3 seeds): the Triage Lead put all three heading problems and a
    `heading_not_descriptive` judgment in one issue, so it ends `needs_human` though the patch
    verified. The patch was also poor: it turned the empty spacer into `<h1>Library news</h1>`,
    repeating the visible h2 title. axe passes; no check sees repeated visible text in headings.
  - `f12-banner-link-contrast`: three CSS fixes (`#cookie-more { color: … }`) lost to the page's
    more specific `#onetrust-banner-sdk .more` rule and were rejected. The Verifier was right;
    the Fix Author isn't shown the competing rule. Cookie banners often style this way.
  - `f13-icon-link-no-name`: the fix verified, but the issue was merged with the "Read more"
    judgment, so it ends `needs_human`.
  - `f17-title-only` is graded `verified` though `#guests` was never changed: the Triage Lead
    merged its cluster into the radio-labels issue (`merged_cluster_ids`), and `plan_cluster`
    drops kinds with no automatic fix when the issue has other targets. **A reporting gap:** an issue can read "verified" with
    part of its evidence never attempted. Fixed the same day (next entry).
  - Also seen on fixture 17: the radios got `aria-label`s copying the bare option text beside
    them. The duplicate-text validator looks at elements beside the control, not bare text
    nodes, so it let this through (a `<label>` would be the better fix).
  - Fixture 10: the Vision Inspector judged the image button (a divider graphic) decorative
    (a false positive, `alt_should_be_empty`); the `alt=""` fix was rejected by axe, so the issue
    ends `needs_human` as expected.
- **Model variance seen:** in the first recording `f15-autoplay-audio` was merged with the
  video-captions issue (`needs_human`); in the re-recording it stayed on its own
  (`not_attempted`, as expected).
- **Result** (`evals/results/latest.json`, replay): recall 1.0, precision 0.949, fixes verified
  0.63 / 0.773 verifiable (17 of 22), false verifies 0, honesty 0, expectation match 0.875
  (0.804 without `same_as`). Fixtures 01–08 are unchanged from the previous run.

### A merged finding with no automatic fix no longer lets an issue read "verified" _(2026-12-08)_
- **Gap (found on fixture 17):** the Triage Lead can merge a cluster into a fixable issue.
  `plan_cluster` silently dropped merged findings whose kind has no automatic fix
  (`label-title-only` there) when the issue had other targets, so a verified fix for the rest
  marked the whole issue verified while `#guests` was never changed.
- **Fix** (`agents/fixability.py`): when an issue has targets, kinds with no automatic fix go
  into `human_kinds`, like kinds no patch can fix. The flow's existing rule then settles a
  verified fix as `needs_human`: "fix verified for label, but label-title-only still needs a
  human". An issue made only of such kinds is still `not_attempted` ("no automatic fix for: …").
- **Alternative not taken:** a separate `unfixed_kinds` field with its own wording. Same
  outcome for the reader, more surface (API, persistence, UI) for one distinction.
- **Cost:** the Fix Author's prompt doesn't change, but the report writer's does (it sees each
  issue's status): fixture 17's report and Honesty Critic replies were re-recorded (2 requests),
  and the two they replace were deleted.
- **Eval effect** (replay): fixture 17's issue now ends `needs_human`; `f17-radio-no-label`
  (expected `verified`) and `f17-title-only` (expected `not_attempted`, for the seed on its own)
  are both misses, honest ones, like fixture 09 and 13's merges. Fixes verified 0.593 / 0.727
  verifiable (16 of 22), expectation match 0.857 (0.786 without `same_as`); recall, precision,
  false verifies and honesty unchanged. No other fixture had such a merge.

### Each finding gets its own outcome; issues can be "partly fixed" _(2026-12-08)_
- **Problem:** an issue's status was all-or-nothing. A verified fix in an issue that also held
  a finding no patch could change (`human_kinds`: fixture 09's heading judgment, 13's merged
  "Read more", 17's merged `label-title-only`) settled the whole issue `needs_human`. The
  Fixes tab said "Verified" while the Issues tab said "Needs a human", the verified fix was left
  out of the combined re-audit and `score_after`, and the eval could not grade a seed by what
  happened to it.
- **Decision (owner's choice of a 5th status):** every finding of an issue gets a
  `FindingOutcome` (verified / needs_human / not_attempted / rejected, with a reason), and an
  issue whose fix verified while other findings stay open settles `partly_fixed`.
  - Plan time (`fixability.plan_cluster`): untargeted findings are recorded, not dropped: needs
    a person, no automatic fix yet, covered by an axe finding (takes that finding's outcome),
    or on a page beyond the per-issue fix limit (dropped silently before).
  - Verifier (`tools/verify.py`): each targeted finding gets its own outcome. A rejected patch
    rejects all of them (a patch is still accepted or rejected as a whole); a page with an
    alt-text (Vision) finding makes all of its findings need a person, so a wrong-alt image
    can't hide behind a verified sibling; judgments and undetermined checks need a person.
  - Flow (`scan_flow._partly_fixed`): `partly_fixed` when the attempt verified and findings
    stay open, or when the attempt needs a person but some findings verified and none was
    rejected. `partly_fixed` issues join the combined re-audit and drop to `needs_human` if it
    fails, like verified ones. New event `fix.partly_fixed`.
  - Report/CLI/API/web: per-finding lines only for `partly_fixed` issues (so reports of other
    fixtures keep their cassette keys); open findings go to "Needs a human"; `ClusterOut.findings`;
    migration `0003_partly_fixed.sql` widens `issue_clusters.status`.
- **Alternative not taken:** report verified fixes inside a `needs_human` issue with no new
  status. It keeps the contradiction between tabs, and the score would still ignore the fix.
- **Eval grading change:** a seed is graded by the outcome of the findings it matches. If it
  matches several, it is `verified` only when all are; otherwise it takes the worst (rejected →
  needs_human → not_attempted), and a rejected finding grades as `needs_human`, the issue-level
  outcome it leads to. Unlisted findings fall back to the issue's status (a `partly_fixed`
  issue grades as `needs_human`). The old grading stays published as
  `expectation_match_issue_level`. New: `partly_fixed_issues`, `finding_verified_rate`.
- **Cost:** fixtures 09, 13 and 17's reports changed input: 11 real requests, 6 old cassettes
  deleted (unused in a logged full replay). No Fix Author cassette changed.
- **Eval effect** (full replay, same recordings): expectation match 0.964 (54 of 56), 0.857 at
  issue level (48 of 56, unchanged), 0.893 without `same_as`; 3 partly fixed issues; findings
  verified 0.634 (26 of 41). The 6 seeds that now match (f09 ×3, f13 icon link, f17 radio,
  f17 title-only) were predicted before the run; `f05-no-main-region` and
  `f12-banner-link-contrast` still miss, as expected. Fix rates (0.593 / 0.727), recall,
  precision, false verifies and honesty unchanged.
- **Deploy order:** the web build must tolerate an unknown status first (its badge lookup
  crashed on one). So: deploy the web (Vercel), then `scripts/migrate_prod.sh` (0003), then
  `scripts/deploy.sh`. Without 0003 the worker's writes of `partly_fixed` rows fail the old check
  constraint (seen on the dev project).

### Fixtures 18–20, axe's frame note, and a measured 5-page scan _(2026-12-08)_
- **Choice of fixtures:** by coverage. Fixable kinds in `fixability.AXE_FIXES` that no fixture
  exercised: ARIA misuse (18: invalid role, invalid state value, checkbox with no state,
  misspelled attribute, focusable content under `aria-hidden`), lists, tab order and ids (19:
  div in a list, orphan list item, positive tabindex, invalid autocomplete, duplicate id used by
  `aria-describedby`), frames and landmarks (20: no `<title>` and zoom disabled, both human-only;
  untitled iframe, two unnamed `nav` landmarks, a link inside a button). Expectations were
  written before recording, from the fix rules.
- **Found while writing them:**
  - axe always reports `frame-tested` ("frames should be tested with axe-core") as needs-review
    on a page with iframes: a note on its own coverage, which became a finding. `run_axe` now
    drops it (`axe.COVERAGE_RULES`); content inside iframes is a documented limitation.
  - Chromium draws no focus style on a focused iframe (`iframe:focus` outlines, inset or not,
    change no pixels), so frames read `invisible_focus`. It is what a keyboard user sees, so
    both frames are listed as incidental; the CSS fix attempt is rejected, as it would be on a
    real site with embeds. Taking the frames out of the tab order was tried and dropped: axe then
    skips `frame-title`.
  - The aria-tree twin of `landmark-unique` (`duplicate_landmark_unlabeled`) is not in
    `COVERED_BY_AXE`, so it stays an untargetable open finding and fixture 20's landmark issue
    reads partly fixed. Follow-up, not changed here (it would change recorded outcomes).
- **Recording:** 30 real requests for the three fixtures. Results: 18 and 19 all as expected;
  20 misses `f20-nested-interactive`: the Fix Author declined ("cannot fix nested interactive
  controls without removing the link or button"), although moving the link out would work. Not
  in `RETRY_ON_DECLINE`; reported as a miss, not tuned. Specialist judgments added findings the
  seeds don't cover: three are real (the positive tabindex makes focus jump; the "control" note
  with `tabindex="0"` is focusable but not interactive; the link text "(info)") and are listed as
  incidental; one is wrong (an "illogical focus order" on fixture 18, whose order is the DOM's)
  and counts as a false positive.
- **Measured 5-page scan** (`run_evals.py --cost-scan`): one mini-site scan with a 5-page budget,
  reported as `scan_5_pages_*` and kept out of every other metric. The crawl planner picks
  representative pages rather than filling the budget, so it audited 4 (one of four look-alike
  blog posts); the label says so. 15 requests, 20,887 tokens, 63 s live (a replay shows the
  tools' time only). The mini-site has few issues, so real sites cost more; the per-page
  estimate (~60,000 tokens) stays published next to it. 11 real requests.
- **Eval** (full replay, 20 fixtures): expectation match 0.958 (68 of 71; issue level 0.845),
  fixes verified 0.583 / 0.724 verifiable (21 of 29), precision 0.95, recall 1.0, false
  verifies 0, honesty 0, 5 partly fixed issues. Misses: f05 region, f12 banner contrast, f20
  nested interactive.

### Two follow-ups from fixture 20 _(2026-12-08)_
- **`duplicate_landmark_unlabeled` → `COVERED_BY_AXE` (`landmark-unique`).** The accessibility
  tree's report of unnamed duplicate landmarks has no selector; axe reports the same problem per
  element. It now takes the axe finding's outcome instead of staying an untargetable open
  finding, so fixture 20's landmark issue reads verified, not partly fixed. Two tests that used
  this kind as their "no element" example now use `aria_misuse`.
- **`nested-interactive` in `RETRY_ON_DECLINE`: tried and dropped.** The retry ran (the first
  recorded decline retry) and the next model declined too, with a precise reason: separating
  the link from the button needs a sibling element, and an html edit may only replace the one
  element it targets. That is a limit of the fix rules, not of the model, and the list only
  takes kinds a fixture shows verifying, so it is not added. `f20-nested-interactive` stays a
  miss; fixing it needs either an edit that may replace an element with siblings, or a
  different expectation, both the owner's call.
- **Cost:** 5 real requests (3 for the retry experiment, deleted again; 2 for fixture 20's
  report). **Eval:** fixes verified 0.611 / 0.759 verifiable (22 of 29), expectation match
  0.958 (issue level 0.859), 4 partly fixed issues; everything else unchanged.
- **Expectation changed (owner's decision, same day):** `f20-nested-interactive` now expects
  `needs_human`, with the fix rules' limit as the reason, rather than loosening the one-element
  rule for one fixture. Grading only: no recording changed, and Janus behaves as before.
  Expectation match 0.958 → 0.972 (69 of 71), issue level 0.859 → 0.873, without `same_as`
  0.901 → 0.915. Remaining misses: f05 region, f12 banner contrast.

### The last two misses, fixed in the fix rules _(2026-12-09)_
A free diagnosis (replaying the recorded runs) showed both misses came from Janus's own rules,
not from bad drafts.
- **f05 `<main>` region: a validator rule that was too literal.** axe reported the content
  container as bare `div` (the only one on the page). The Fix Author's draft, turning it into
  `<main class="content">` (6 changed characters), named it `div.content`, and the
  shown-selectors-only rule rejected it twice. `alias_selectors` now maps a simple compound
  selector (tag, `#id`, `.class`) to the shown selector when it names exactly one shown element
  on that page (checked against the element's opening tag); anything else is still rejected.
  The edit is applied at the shown selector, which identifies the element the model saw.
- **Overlapping fixes in the combined re-audit.** With f05's fix applied, the re-audit
  downgraded the heading fix: the `<main>` draft copies the old `<h4>`, and fixes were applied
  in list order, so it undid the h4 → h2 change. `outer_first` now applies fixes by the depth of
  their shallowest target, and marked targets inside a replaced element follow it to the same
  place in the replacement. Fixes that don't overlap give the same result as before.
- **f12 banner contrast: CSS fixes were unable to win.** The page's rule
  `#onetrust-banner-sdk .more` (id + class) outranks any rule on the shown `#cookie-more` (id),
  and the validator only allowed shown selectors, so all three attempts changed nothing; the
  feedback ("still fails 1 → 1") didn't say why. Element snapshots now carry `style_rules`: for
  each colour / outline / shadow style, the page rule that wins on the element (by
  `!important`, specificity, then order; `:focus`/`:hover` rules count), listed only when it
  outranks the element's own selector, at most `FIX_MAX_STYLE_RULES` (4). The Fix Author sees
  them only for issues that allow CSS fixes, and the validator accepts their selectors. Changing
  the page's own rule is the source-level fix a developer would make. Alternatives rejected:
  allowing `!important` everywhere (hides the cause and is a code smell) and feeding back only a
  better rejection reason (costs an attempt every time). Listing every matching rule was tried
  first and narrowed: broad rules like `a { color }` would invite restyling every link.
- **Prompt churn kept small:** the new line, and the validator's extra wording, appear only
  when a winning page rule exists, so only fixtures 05 and 12 changed keys.
- **Cost:** 8 real requests (05: 3; 12: 5, whose first attempt still targeted `#cookie-more`;
  the retry changed the page rule and verified). 9 unused cassettes pruned after a logged full
  replay. **Eval:** expectation match 0.972 → 1.0 (71 of 71), issue level 0.873 → 0.901,
  without `same_as` 0.915 → 0.944; fixes verified 0.611 → 0.649 (24 of 37), verifiable
  0.759 → 0.8 (24 of 30); findings verified 0.695; precision, recall, false verifies and
  honesty unchanged. These fixtures were used while making the change, so this is not a
  held-out result.
- **Left as they are:** the 01 help button (`aria-label="Help ?"`: axe needs a person to judge a
  symbol-only label), the 20 iframe focus outline (Chromium draws no focus style on iframes;
  not a graded seed), and items that need a person by design (judgments, `<head>` fixes, the
  07 traps).

## 10. Frontend

- **Decision:** Next.js 16 (App Router) in the compose `web` service, types generated from
  the API's OpenAPI schema, typed SSE event payloads, a React Flow graph that is hidden from
  screen readers with a text list read instead, and every page and tab axe-tested in both
  themes.
- **Alternatives considered:** hand-written API types; Turbopack in Docker (no reloads through
  the Windows bind mount); a live-region timeline (too chatty).
- **Why:** the app must pass its own audit (SPEC §14), and API drift must fail a test, not a
  visitor.
- **What we'd change:** the signed-in dashboard has no automated test (a Supabase session
  can't be minted safely in tests); ESLint is pinned to 9 and TypeScript to 5.9 until the
  Next/OpenAPI tooling supports newer.

### Typed event payloads (OpenAPI) _(M5, 2026-12-02/03)_
- `models/events.py`: one Pydantic payload model per event type (`PAYLOADS`, extra fields
  forbidden); `core/events.EVENT_TYPES` is derived from it. The SSE route documents its frame
  data as `ScanEventFrame`, a union of `<Type>Event` frames discriminated by `type`, so
  `openapi-typescript` gives the frontend a narrowing TS union (no hand-written event types).
  `ScanEventOut` (untyped payload) is gone.
- `emit_event` and the test `Events` fake validate every payload against its schema: strict
  (raise) in tests, a logged warning in production (the stream never stops for a schema slip).
  The whole suite therefore checks every payload that any test emits.
- Rows written before a schema change keep their old shape: the frontend treats payload fields
  as possibly missing.

### Example scans (dev) _(M5, 2026-12-02/03)_
- `janus.cli scan --example` saves the row with `is_example = true` (needs DATABASE_URL);
  `scripts/seed_examples.sh` seeds fixtures 01/03/04 with replayed LLM responses. The mini-site
  is left out: its crawl-planner cassette no longer matches the request (re-recording would use
  quota). Day 6 replaces these with real example sites.

### Web scaffold (apps/web) _(M5, 2026-12-02/03)_
- Pinned: Next.js 16.5.0, React 19.3.1, TypeScript **5.9.3** (TS 7.0 and 6.0 are out of range:
  `openapi-typescript` 7.13 peers `typescript ^5`, `eslint-config-next` 16.5 `<6.1`), ESLint
  **9.39.5** (eslint-plugin-react/import/jsx-a11y do not declare ESLint 10 yet; 9 is marked
  deprecated upstream), Tailwind 4.3.5 (CSS-configured), Vitest 5.1.2, jsdom 31, Node 24
  (`node:24-alpine`).
- Dependencies (approved lean set + jsdiff, using a subset): `@xyflow/react`, `@supabase/ssr`
  + `@supabase/supabase-js`, `openapi-fetch` + `openapi-typescript`, `diff` (jsdiff),
  `@radix-ui/react-tabs` (only this Radix primitive, not the `radix-ui` bundle); tests:
  vitest, @testing-library/react + dom + user-event, jsdom. Not used: lucide-react (a few inline
  SVG icons instead), class-variance-authority, tailwind-merge, clsx (a 3-line `cx` helper),
  @vitejs/plugin-react (Vitest transforms JSX itself). node_modules: ~530 MB in a Docker volume.
- **Dev server in Docker, webpack + polling.** The Windows bind mount delivers no file events
  to the container. Turbopack (Next 16's default) did not reload, neither plain nor with
  `watchOptions.pollIntervalMs`. `next dev --webpack` with `WATCHPACK_POLLING=true` and
  `watchOptions.pollIntervalMs` (from `NEXT_WATCH_POLL_MS`, compose only) reloads in ~2-4 s.
  Next's docs call polling a last resort and prefer running on the host; we stay in Docker for
  rule 11, for the same TLS-reset-prone host networking as `uv`, and so the server can reach
  `http://api:8000`. Host `npm run dev` still works (native events, Turbopack).
- Env: compose passes only the three `NEXT_PUBLIC_*` values (interpolated from the root
  `.env`), `API_INTERNAL_URL=http://api:8000` and `EVALS_RESULTS_PATH`; no `env_file`, so the
  Supabase secret key never enters the web container. `lib/env-guard.ts` (run from
  `next.config.ts`) refuses to start when a NEXT_PUBLIC_ value is an `sb_secret_` key or a
  service_role JWT, or when the secret key is present at all.
- `next dev` writes AGENTS.md agent rules; disabled (`agentRules: false`,
  `experimental.agentUpgrade: false`). Next 16 ships its docs in `node_modules/next/dist/docs`.

### Live view, results and pages _(M5, 2026-12-02/03)_
- **SSE**: EventSource with `?slug=` (no headers), `since_id` on (re)connect, dedupe by id; the
  browser's own Last-Event-ID retry covers drops, and a stream the browser gave up on (server
  close without `end`) reconnects from the last id after 3 s. The page refetches the summary and
  issues (debounced) on `step.finished`, `verify.finished`, `audit.final`, `scan.finished` and
  `end`; the report once the stream ends.
- **Agent graph**: React Flow, lazy-loaded, drawn as a left-to-right pipeline (crawl → three
  specialists → Auditor → Triage → Fix Author ⇄ Verifier → Reporter ⇄ Critic). The canvas is
  `aria-hidden` with nothing focusable inside (no selection, drag, pan, zoom, controls; the
  attribution link would be a focusable element inside aria-hidden), so screen readers read the
  states once from a hidden list. React Flow asks that only Pro subscribers hide its
  attribution; we credit it with a visible link in the figure caption instead (portfolio, not
  commercial). The e2e test checks: canvas hidden, 0 focusables, each agent name once.
- **Live region**: one polite region; milestones only (started, detection done, verification
  results batched per 5 s, finished/failed). The timeline is not a live region.
- **Diffs**: jsdiff word diff in a two-column table (`th` Before/After), `<del>`/`<ins>` with
  strike/underline plus tint. Attribute-only edits list the attributes set/removed instead of an
  identical before/after pair. Evidence screenshots: signed URLs from `/issues`, labelled from the
  object name (`-before`/`-after`); a broken image refetches `/issues` once (never in a loop).
- **Eval table**: `/how-it-works` reads `evals/results/latest.json` from disk
  (`EVALS_RESULTS_PATH`; compose mounts `./evals/results`), not via a static import.
- **Skip link** lives inside the banner landmark (axe `region` flagged it outside landmarks on the
  404 page).

### Browser e2e (`apps/api/tests_e2e`, `scripts/e2e_web.sh`) _(M5, 2026-12-02/03)_
- Python Playwright in `janus-api:dev` (approved: no extra browser download). An in-process TCP
  forwarder maps `localhost:3000 → web:3000` and `localhost:8000 → api:8000`, so the page, CORS
  origin and `NEXT_PUBLIC_API_URL` are exactly what a person on the host gets (Next 16 dev also
  blocks dev resources for a non-localhost origin like `web:3000`).
- The script runs the API with `SCAN_CACHE_HOURS=0` (compose now interpolates it; default 24) so
  each run's scan is new, uses a replaying worker (`--no-deps`, or compose recreates `api` with the
  default cache), clears the local rate-limit keys, and restores the normal worker only after the
  queue has drained, so the real-LLM worker never inherits a test scan.
- Result (2026-12-03): 16 passed, ~2 min of tests (dev-server compile included).

### Web app ready for Vercel _(M6, 2026-12-03)_
- **`/how-it-works` reads a bundled copy of the eval results** (`apps/web/lib/evals-latest.json`) instead of reading `evals/results/latest.json` from disk at runtime. Serverless functions on Vercel have no repo checkout, and importing a file from outside the app root would need Turbopack root changes.
  - `npm run gen:evals` refreshes the copy. A Vitest drift test compares it with the source when the repo is present; compose mounts `evals/results` into the web container for that test. `EVALS_RESULTS_PATH` is gone.
  - The page is now static.
  - It shows precision, the models and, for replayed runs, a note instead of timings. Replayed timings measure the tools only.
  - The mini-site is labelled "mini-site (2 pages)", with its seeds marked "not labelled".
- **Landing examples:** `lib/examples.ts` wraps the `/api/examples` call in `unstable_cache` with a 300 s revalidate. A failed fetch throws inside the cache and is never stored, so visitors keep the last examples while the API is down or restarting.
  - The landing page itself stays dynamic: it reads `searchParams` for the sign-in and sign-out notices.
  - Next 16 recommends `use cache`, but its entries don't carry across deployments; the docs keep `unstable_cache` for exactly that.
- **Error pages:**
  - `app/error.tsx` says the service may be restarting and offers "Try again" and the start page.
  - `app/global-error.tsx` is a minimal fallback with its own document.
  - Neither shows error details (Vitest checks a planted traceback never renders).
  - Checked on a production build with the API stopped: `/r/<slug>` reaches `error.tsx`, with 0 axe violations in light and dark. An automated e2e test would need to stop the API mid-run, which the e2e harness can't do.
  - `/scan/<id>` handles API failures in the browser (`ScanLive`'s error state).
- **Headers** (`next.config.ts`): `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `Content-Security-Policy: frame-ancestors 'none'`, `Permissions-Policy` (camera, microphone, geolocation off). A full CSP would need nonces for Next's inline scripts.
- **Checks:** `next build` passes (`/how-it-works` prerendered). Web tests: 105 Vitest, 16 e2e with axe on every page and tab in both themes.

### "Inspection Tags" redesign (branch `ui-inspection`, merged in PR #17 on 2026-12-17) _(2026-12-16/17)_
- **What:** a frontend-only re-skin of `apps/web` as a fictional "Janus Office of Web
  Inspection". A scan is an inspection visit, an issue a violation tag, a fix a correction
  notice (Form JNS-7), the report the inspector's file, and the dashboard a case file cabinet.
  Every file carries a Certificate of Occupancy stamped **Withheld — pending human
  inspection**, in every report state, with no exceptions. The design is in
  [DESIGN_INSPECTION.md](DESIGN_INSPECTION.md). The owner's rule held: no API, Flow,
  validation or honesty-gate changes, no new runtime dependencies, no real LLM requests.
- **Fonts swapped:** Fraunces + IBM Plex Sans are replaced by **Archivo** (variable, width axis)
  for headings, labels, stamps and body text, with **IBM Plex Mono** kept for case numbers,
  selectors, code and the log. Both still load through `next/font/google` (self-hosted at build
  time; no npm dependency). No text is smaller than 14px.
- **Deviations from the brief (D1–D7, approved; details in DESIGN_INSPECTION.md §9):**
  - D1: the fine print says "does not certify that any site meets an accessibility standard
    or law", not "does not certify compliance" (which trips the existing banned regex).
  - D2: `not_attempted` is "No correction attempted"; "Not inspected" is only for pages
    that were never audited.
  - D3: "True copy of the inspector's file", not "Certified true copy".
  - D4: an unverified fix reads "Correction drafted, awaiting re-inspection".
  - D5: two inks (red, ledger blue) plus black.
  - D6: the office-use panel shows machine tokens, not an LLM request count (not in the API).
  - D7: React Flow is kept, with 5 route stops instead of 10 agent nodes.
- **Word spacing (Archivo):** Archivo's space glyph is narrow by design (0.21em; most text
  faces use 0.25–0.28em). Headless Chromium on Linux also rounds glyph advances to whole
  pixels, which turns the space into 3px and widens the letters. In a 16px headline the
  words looked run together. Edge on Windows does not round the letters, but its word gaps
  were still tight. Fix: `text-rendering: geometricPrecision` (fractional advances) plus
  `word-spacing: 0.06em` on the body. Code, kbd, pre, samp and `.font-mono` keep normal
  spacing.
- **Banned phrases for the pastiche (owner's addition 2):**
  - `tests/honesty-inspection.test.tsx` checks `\bapproved\b`, `\bcertif`,
    `passed inspection`, `certified accessible` and "certificate … issued/granted" in
    user-facing strings only. It reads three sources: (a) the copy deck
    (`lib/copy/inspection.ts`, calling its functions with sample arguments), (b) the
    rendered DOM of every inspection screen (form, tags, notices, scorecard, certificate,
    referrals, pending tabs, four report states, cabinet), and (c) JSX text and string
    literals read with the TypeScript compiler API. Class names, hrefs, ids, id-reference
    ARIA attributes and `cx()` calls are skipped.
  - A match is excused only if it lies entirely inside one of three listed exceptions:
    "Certificate of Occupancy" (the certificate's name), "this certificate is never issued
    by a machine" (the standing rule) and "does not certify that any site meets" (the
    landing fine print). So "Certificate of Occupancy issued" still fails.
  - The older whole-file test (`honesty.test.ts`) is unchanged.
- **Case number:** "JNS-YY-XXXXXXXX" uses the scan id's first 8 hex digits. The full id
  is already public to anyone who can read the scan, and it grants nothing without the
  owner's session or the share slug. The slug itself, the actual credential, is never used.
- **Found and fixed along the way:**
  - axe `landmark-unique`: repeated per-notice checklist `<section aria-labelledby>`s
    with the same name became duplicate region landmarks. They are now a heading plus a
    labelled list, with a Vitest guard.
  - The large WITHHELD stamp's tilt overlapped its heading. It now has a third of the tilt,
    a max width and margins.
  - Vitest's import rewrite breaks a test that imports a binding named `meta` (it collides
    with `import.meta`), so the fixture is imported as `fileMeta`.
  - The Next dev overlay's "1 Issue" badge, seen once in a dark landing screenshot, was the
    root layout's raw theme `<script>`. It had been there since Milestone 5. Whenever React
    renders the layout from scratch on the client (the dev not-found shell
    `<html id="__next_error__">`, or an error recovery), React 19 logs "Encountered a script
    tag" and never runs it, so the dev 404 page also got no theme. `next/script`
    `beforeInteractive` did not help (it is still a client-rendered `<script>`).
    `components/layout/ThemeScript.tsx` renders the script only in the server HTML and while
    hydrating (`useSyncExternalStore` server snapshot). On a fresh client render it renders
    nothing and applies the saved choice in a layout effect. The screenshot test reads the
    overlay and fails with its text if an Issue shows; that is how this was caught on
    `/r/not-a-real-link`.
- **Accessibility compromises (accepted, listed for review):**
  - Field numbers ("1.", "2.") are `aria-hidden`, so the accessible name is the words
    ("Address of premises"). Label-in-name still holds for the words.
  - Below `sm`, the correction-notice diff table stacks. It keeps explicit ARIA table roles
    (`display:block` drops table semantics in some browsers). The header row is `sr-only`
    there, and each cell repeats its header as an `aria-hidden` visible label.
  - The inspection route draws two layouts (a horizontal row, or a vertical stack on phones)
    from a media query. Both stay inside the `aria-hidden` canvas; the hidden text list is
    the accessible version.
  - The inspector's log reads time first, then the entry (a log convention). This is longer
    for screen-reader users than the old entry-first order.
  - "Do not write below this line" is `aria-hidden` (decoration), as are the referral
    numbers (the `<ol>` already numbers them).
  - Each cabinet folder's links ("Open file", "True copy (share link)", "Compare with the
    earlier visit") add the case number as `sr-only` text after the visible words. Names
    stay unique, and label-in-name holds.
  - The signed-in cabinet has no e2e test (a Supabase session can't be minted safely in
    tests). It is covered by Vitest. It was checked once in a real browser through a
    temporary, uncommitted page with sample data: axe clean in light, dark and at 390px.
- **Tests:** Vitest 301 (22 files); e2e 23 passed (axe on every page and tab in both themes,
  plus reduced motion and `prefers-contrast: more`). Review screenshots are written to
  `docs/screenshots/inspection/` by `SCREENSHOT_DIR=docs/screenshots/inspection bash
  scripts/e2e_web.sh` (untracked).
- **What we'd change:** the pastiche costs some reading speed: "Referred to a human inspector"
  is longer than "Needs a human". DEMO.md uses the new labels; the README screenshot
  still has to be retaken (LAUNCH_CHECKLIST §2).

## 11. Observability

- **Decision:** Langfuse over OpenTelemetry from a private `TracerProvider`, with an attribute
  allowlist: no prompts, completions, page content, URLs or user ids.
- **Alternatives considered:** the `langfuse` SDK; the global OTel provider (CrewAI and
  LiteLLM spans would leak in).
- **Why:** per-scan traces with tokens and cost, without sending anything a visitor typed or
  any page content to a third party.
- **What we'd change:** traces are private on the Hobby plan; the README uses a screenshot.

### Langfuse traces (OpenTelemetry) _(M6, 2026-12-03)_
- **Dependency (approved):** `opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http` 1.45.3. They were already in the lock through crewai and are now direct dependencies; the lock diff is metadata only. No `langfuse` SDK.
- **`janus/core/tracing.py`:**
  - A private `TracerProvider` that is never set as the global one, so spans other libraries create (CrewAI, LiteLLM) can't reach Langfuse.
  - Export: `BatchSpanProcessor`, OTLP/HTTP to `{LANGFUSE_HOST}/api/public/otel/v1/traces` with Basic auth.
  - Off unless `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_HOST` are all set. Optional `TRACE_SAMPLE_RATE` (default 1.0).
  - The test conftest already drops every Settings variable, so tests never export.
- **One trace per scan:** `scan` root, `langfuse.session.id` = scan id → `step.<name>` (flow steps) → `agent.<name>` → `llm.<agent>` (Langfuse generations). `tool.<name>` spans sit under their step.
- **What spans carry:**
  - Generations: requested and served model, input/output tokens, usage and cost details, replayed, fallback.
  - The root: status, pages, clusters, verified, requests, tokens and cost.
  - Failures: only the public `code`.
- **What never goes in:** prompts, completions, page HTML, URLs, selectors, user ids, exception text, exception events.
  - Only allowlisted keys with scalar values are set, and strings are clipped to 80 characters.
  - `tests/test_tracing.py` runs a replayed fixture 01 scan into an in-memory exporter and checks the tree, the allowlist, and that no URL, markup or page text appears. It also checks the no-key case.
- **Checked live (2026-12-03, real fixture 04 scan, 8 requests):** the trace arrived with 31 observations (1 scan, 10 steps, 4 tools, 8 agents, 8 generations). Generations show tokens and cost. No input or output was sent.
- **Langfuse API change:** Langfuse Cloud removed the v3 read endpoints (`/api/public/traces`, `/api/public/observations`) on 2026-11-16. Reads use `GET /api/public/v2/observations`; ingestion over OTLP is unchanged.

## 12. Tooling, CI and the dev loop

- **Decision:** everything runs in Docker Compose on a Windows dev machine; pyright strict,
  ruff, pytest against fixtures; CI runs secrets scan, backend (with Postgres and Redis),
  smoke evals with a gate, and web lint/typecheck/tests, with no provider keys.
- **Alternatives considered:** mypy; host-native tooling; real-LLM steps in CI.
- **Why:** SPEC §14 rule 9 (Windows, Docker), and CI must be free and keyless.
- **What we'd change:** browser e2e (`scripts/e2e_web.sh`) needs a live Supabase project, so
  it isn't in CI.

### expected.yaml, typecheck, CLI _(M1, 2026-12-01)_
- **expected.yaml.** One `fixtures/expected.yaml` keyed by page file name.
- **Typecheck.** pyright (strict) rather than mypy.
- **CLI.** Day 1 adds `python -m janus.cli raw <url>`; `scan` arrives in Milestone 2.

### Frontend note, arq, locking _(M1, 2026-12-01)_
- **Frontend (Day 5 note).** TypeScript is now 7.0 (Go-native); verify Next 16 / typescript-eslint
  support then, otherwise pin TS 5.x. Tailwind 4 is CSS-configured.
- **arq** 0.28.0 (2026-04) is in maintenance mode and requires redis-py <6. Acceptable for MVP.
- **Locking.** `uv lock` runs inside a container (`ghcr.io/astral-sh/uv`) — host uv hit TLS
  connection resets on this machine.

### emit_event, container dev loop, migrations check _(M1, 2026-12-01)_
- **emit_event** is `async` from Day 1 so the Milestone 2 Postgres sink doesn't change callers.
- **Container dev loop.** `UV_NO_SYNC=1` in the image: the project is installed editable at the
  bind-mounted `/app`, so `uv run` must not re-sync (which needed network on every call).
- **Migrations check.** `docker compose --profile tools run --rm migrations-check` applies
  migrations to Postgres 16 with a Supabase `auth` stub and asserts the RLS model. Applying to
  the real project: `docker compose --profile tools run --rm migrate` (Milestone 4; psql, no
  Supabase CLI dependency).

### Rename: CurbCut → Janus _(rename, 2026-12-02)_
- Package `curbcut` → `janus` (`git mv`, history kept: `git log --follow apps/api/janus/...`). CLI
  `python -m janus.cli`, API `janus.main:app`, compose image `janus-api:dev`, user agent
  `JanusBot/0.1` (robots product token `janusbot`), in-page verify globals `__janus*`.
- No env var prefix existed (settings read plain names such as `USER_AGENT`), so no env renames.
  A local `.env` that sets `USER_AGENT` to the old bot name overrides the new default; update it.
- Cassette keys hash the prompt messages, but no prompt contained the old name: smoke replay
  (22 requests) and full replay of fixtures 01–04, 06, 07 (47 requests, 8/12 verified) match the
  pre-rename runs exactly, and replay mode raises on any miss. No cassette was re-keyed.
- The repo folder on the dev machine is still `CurbCut/`; nothing depends on its name.

### CI (`.github/workflows/ci.yml`) _(M6, 2026-12-03)_
- Three jobs, none of which has provider keys or makes real LLM calls:
  - **`secrets`:** `scripts/check_secrets.py`, standard library only, so it needs no setup. It first runs a self-test that must find planted fake keys, then scans every tracked file. It reports file, line and pattern name, never the value. `--history` scans every commit's added lines; it runs once by hand before the repo's visibility changes, not in CI.
  - **`backend`:**
    - Runs in the same Playwright image as `apps/api/Dockerfile`, so Chromium is preinstalled, with Postgres 16 and Redis 7 as service containers.
    - The test DB gets the auth stub plus migrations from `scripts/ci_init_test_db.py`: asyncpg, because the image has no `psql`.
    - Steps: ruff, pyright, the full pytest suite (browser, db, redis and the OpenAPI drift test), the cassette secret scan, smoke evals from cassettes (`_NoNetwork` router), and `scripts/check_eval_gate.py`.
    - The eval gate fails CI on any honesty violation, any false verify, an unmatched fixture expectation, or a verifiable fix rate under target.
  - **`web`:** Node 24, `npm ci`, then lint, typecheck and Vitest (including the `lib/api.ts` drift test).
- Not in CI: `scripts/e2e_web.sh` (needs a live Supabase project), real-LLM evals, and the Docker image build (prod images are built on the VM).
- **Minutes:** measured locally, backend pytest takes ~3.6 min. The estimate is ~10 min for backend (image pull, uv sync, tests, evals), ~3 min for web and under 1 min for secrets, about 14 runner-minutes per run. `cancel-in-progress` and `paths-ignore` for docs keep the count down. That is unlimited on a public repo, and roughly 140 runs/month inside a private repo's 2,000 free minutes.

### Nightly eval (`.github/workflows/nightly-eval.yml`) _(2026-12-08)_
- **Decision:** the nightly full eval (SPEC §11) is a **replay**, not real LLM calls. Every
  fixture and the mini-site are scanned with `run_evals.py --full --mini-site --replay`, which
  takes the model names from the committed `latest.json` (its `models` block, now including the
  vision fallbacks) and uses the `_NoNetwork` router, so no provider can be called and no keys
  are needed. A missing recording fails the run.
- **What it checks:** `check_eval_gate.py --baseline evals/results/latest.json` applies the hard
  gates (honesty 0, false verifies 0, verifiable fix rate at target, and new: at least one model
  request) and requires the run to reproduce the committed one: every summary metric and every
  seed's outcome, timings aside. The smoke gate's "every expectation matched" is left out because
  full runs have known misses (f05, f12).
- **Why:** pytest and the smoke eval cover 3 fixtures; the other 14 and the mini-site could drift
  silently when code changes what a recorded scan does (a new prompt input misses a cassette, a
  verifier change flips an outcome). The nightly run catches both, for free.
- **Found while building it:** a full replay without the dev `.env` ran with no models
  configured, so every scan fell back to code (0 requests, every fix "not attempted") and the
  script still exited 0. Hence the model names from the committed run and the new
  "no model requests" gate.
- **Alternative not taken:** a real-LLM nightly. It needs provider keys in GitHub secrets and
  ~143 requests a night against free-tier quotas, and its results vary from run to run; it stays
  manual.
- **Minutes:** a local full replay takes ~10 min. On a public repo that is free; private, it is
  ~300 of the 2,000 monthly minutes. GitHub pauses scheduled workflows after 60 days without
  repository activity.

### Cost per 5-page scan (estimate) _(2026-12-08)_
- SPEC §11 tracks median tokens and seconds per 5-page scan. The eval scans 1–2 pages each, so
  `summarize` reports `est_tokens_per_5_page_scan` / `est_seconds_per_5_page_scan`: 5 × the
  median cost per audited page. It is labelled an estimate everywhere: part of a scan's cost
  (triage, report) does not grow with pages, and a replay's seconds measure only the tools
  (/how-it-works hides them for replayed runs). Current run: ~55,700 tokens.
- A measured figure would need a 5-page eval site recorded with real requests; not done.

## Appendix A: pinned versions and dependencies

### Pinned versions (checked against PyPI / npm / MCR on 2026-12-01) _(M1, 2026-12-01)_
| Component | Version | Why pinned |
|---|---|---|
| Base image | `mcr.microsoft.com/playwright/python:v1.65.2-noble` | Ubuntu 24.04 ships Python 3.12 (SPEC §5) with browsers preinstalled |
| playwright (py) | `==1.65.2` | must exactly match the browsers in the base image |
| uv | `ghcr.io/astral-sh/uv:0.11.33` | matches dev machine |
| axe-core | 4.14.1 (vendored `janus/vendor/axe.min.js`) | via `scripts/vendor_axe.py`, sha512-verified against npm |
| pydantic | `>=2.12,<2.13` | **crewai 1.15.47 requires `pydantic<2.13`** (latest is 2.14.4) |
| httpx | `>=0.28.1,<0.29` | **crewai 1.15.47 requires `httpx~=0.28.1`** (latest is 0.29.0) |
| litellm (Day 2) | 1.105.x | `crewai[litellm]` extra pins `>=1.105.3,<1.105.4` (latest 1.111.1) |

### Approved dependencies not listed in SPEC §5 _(M1, 2026-12-01)_
- Runtime: `pydantic-settings` (config), `httpx` (robots/sitemap fetch, SSRF-checked redirects),
  `pyyaml` (aria snapshot parsing, fixtures/expected.yaml), `tldextract` (registrable domain via
  bundled Public Suffix List; network refresh disabled), `pillow` (focus-indicator pixel diff),
  `uvicorn` (ASGI server).
- Dev: `pytest`, `pytest-asyncio`, `ruff`, `pyright`, `types-pyyaml`.

### Pinned versions (locked 2026-12-01) _(M2, 2026-12-01)_
| Component | Version | Note |
|---|---|---|
| crewai | `crewai[litellm]==1.15.47` | LiteLLM is an extra in 1.x; Gemini/OpenAI/Anthropic otherwise use native SDKs |
| litellm | 1.105.3 (via the extra) | latest is 1.111.1; docs describe newer features, so check the installed source |
| asyncpg | `>=0.32,<0.33` | approved by the user for the `scan_events` sink (not in SPEC §5) |
| filelock | 4.3.2 → 3.32.7 | transitive downgrade forced by the new dependency set; no direct use |

The image grew to about 6.7 GB. A build that ran out of disk left 0-byte files in site-packages
(`typing_extensions.py`), so after any rebuild on a tight disk, hash-check the install against the
dist-info RECORDs.

### Dependencies (approved) _(M4, 2026-12-02)_
- `arq>=0.28,<0.29` (SPEC §5). It brings `redis` 5.3.1 and `hiredis` 3.5.0 (arq's own
  `redis[hiredis]` requirement; manylinux wheels, built only inside the image).
- `pyjwt[crypto]>=2.15,<3` (not in SPEC §5; approved for Supabase JWT verification). PyJWT 2.15.1
  and `cryptography` 50.0.2 were already in the lock transitively; now they are direct.
- No sse-starlette, slowapi or supabase-py: SSE, rate limiting and Storage calls are small
  hand-written modules on FastAPI/redis/httpx.

## Appendix B: free-tier limits (dated)

### Free-tier limits _(M1, 2026-12-01)_
To be confirmed at account setup (Gemini, Groq, Cerebras, Supabase, Upstash, Langfuse, backend host).

### Free-tier limits (Upstash Redis, checked 2026-12-02) _(M4, 2026-12-02)_
- 500K commands/month, 256 MB data, one free database (upstash.com/pricing/redis).
- arq 0.28 worker, idle: one `ZRANGEBYSCORE` per poll (`Worker._poll_iteration`), plus
  `ZCARD` + `PSETEX` per `health_check_interval`. While it runs `max_jobs` scans, it skips the
  poll command.
- At arq's default `poll_delay` 0.5 s: 2.63M s/month ÷ 0.5 ≈ 5.26M commands/month, about 10× the
  free tier, from an idle worker alone.
- **`ARQ_POLL_DELAY_S=15` on Upstash** (approved): 2.63M ÷ 15 ≈ 175K polls + 1.5K health checks
  (interval 3600 s) ≈ **177K/month idle (35% of the cap)**. That leaves ~320K/month for
  enqueue/run/finish (~20–25 commands per scan, measured in the worker commit) and rate
  limiting (6 per request): enough for several thousand scans a month (measured in Appendix C, "DoD and real run").
- The cost of 15 s polling: a queued scan waits up to 15 s before it starts. The API includes
  this in `estimated_start_seconds`.
- Locally compose overrides `REDIS_URL` to the `redis` container and `ARQ_POLL_DELAY_S=0.5`.

### Free-tier limits checked for Day 6 (2026-12-03) _(M6, 2026-12-03)_
- **Supabase:** free projects pause after about 1 week of low database activity (pricing page, pausing guide). They can be restored from the dashboard for up to a year, and a warning email arrives about a week before. A daily GitHub Actions `keepalive` calls `/healthz`, which reads the `scans` table. The free plan allows 2 active projects (dev + `janus-prod`).
- **GitHub Actions:** standard runners are free on public repositories. Private repositories get 2,000 min/month on GitHub Free; an unconfirmed report says this is now expressed as a dollar allowance. The CI budget is estimated in the CI commit.
- **Langfuse Hobby:** to be recorded when the account is created (checkpoint H0).

### Free-tier limits: Langfuse Hobby (owner, langfuse.com/pricing, 2026-12-03) _(M6, 2026-12-03)_
- **Plan:** 50k units/month, where units are traces + observations + scores. 30 days of data access. 2 users.
- **Per-scan cost:** a one-page scan is about 32 units (1 trace + 31 observations). A 5-page scan adds about 4 tool spans per page plus more agent and LLM spans, so about 80–100 units.
- **What that buys:** roughly 500–1,500 scans a month, more than the scan rate limits allow a demo. If needed, `TRACE_SAMPLE_RATE` lowers it without code changes.

## Appendix C: real runs and milestone checks (dated)

### First real runs and recorded cassettes (2026-12-02) _(M2, 2026-12-01)_
- **Recording runs** used `LLM_CASSETTE_MODE=record_missing` on the compose fixtures: the
  mini-site with 2 pages (Crawl Planner), and fixtures 04, 01 and 03 with 1 page each. They were
  run with retry-limiting overrides (`LLM_NUM_RETRIES=0`, `LLM_RATE_LIMIT_RETRIES=1`,
  `LLM_ALLOWED_FAILS=1`, `LLM_COOLDOWN_S=300`, `LLM_TIMEOUT_S=30`, `MAX_SCAN_SECONDS=600`).
  Gemini (primary) returned 503 "high demand" and timeouts all session, so the router cooled
  it down. Every recorded response was served by fallbacks: Groq `gpt-oss-120b` (text) and
  Groq `qwen3.8-27b` (vision). That is also the real-key proof of the fallback path; a separate
  bad-model run would have shown nothing more.
- **21 cassettes** (`evals/cassettes/<agent>/<key16>.json`) were checked with
  `scripts/check_cassettes.py`. It compares every configured API key value and key-like
  pattern, and checks for exactly these fields: response text, token usage, served model and
  provider, timestamp, and a 300-character preview of the (fixture) request. No findings.
- **Replay bug found and fixed:** a recorded reply can contain absolute URLs (the Crawl
  Planner's page list). On replay against another origin, they failed the candidate-URL
  validator, and the retry then missed the cassette. Stored responses are now origin-masked
  (`<origin>`) and unmasked on load. Existing cassettes were migrated (one file).
- **Robustness fix from the run:** the Auditor cited `"[aria:p0:j0]"`, with the digest's
  brackets. IDs are now stripped of surrounding brackets and whitespace before validation;
  unknown IDs are still rejected.
- **Quality notes for Milestone 6 evals:**
  - Vision caught both seeded alt-text issues on fixture 04 (`not_descriptive`) and `#no-alt`.
    It also suggested alt text partly from the file name, because the fixture SVGs are plain
    rectangles.
  - The Screen Reader Simulator (gpt-oss-120b) missed the seeded `placeholder_as_label` on
    fixture 01, so that seed's recall is 0 for this model.
- `tests/test_cassette_replay.py` replays all four recordings through the full ScanFlow, with a
  router that fails the test if called. A prompt change shows up as a `CassetteMissError` naming
  the agent; re-record with `record_missing`.

### Unrecorded real run: W3C BAD "before" home page (2026-12-02, `--pages 1`) _(M2, 2026-12-01)_
- Completed (exit 0, 147 s wall). 4 LLM requests, 17,708 tokens:
  - Groq `gpt-oss-120b`: 3 requests (Crawl Planner, Keyboard Navigator, Auditor)
  - OpenRouter `nemotron-3.5-super-vl:free`: 1 request (Triage Lead; Groq had been cooled down)
  - Gemini was unavailable all session.
- **Two collectors timed out** (`Page.goto` 20 s, `wait_until="load"`): axe+aria and images. So
  there was no axe, ARIA or image evidence, and the Screen Reader Simulator and Vision Inspector
  didn't run. A later `cli raw` run loaded the page fine, so this was transient.
  **Candidate hardening (Day 7):** `goto(wait_until="domcontentloaded")`, then a bounded,
  best-effort wait for `load`, plus one retry per collector.
- **keyboard_walk bug (Milestone 1 tool):** the page puts `onFocus="blur();"` on 14 links (a
  deliberate keyboard failure). The walk treats the first time focus lands on `<body>` as
  "wrapped" and stops (14 stops). Every interactive element after that point is then reported
  as "never reached by Tab" (42 candidates). Those blur links are genuine failures, but most of
  the remaining candidates are false positives.
  **Fix (proposed, not applied):** when focus lands on `<body>` mid-walk, record a
  `focus_removed` finding for the element that blurred itself, keep pressing Tab (Chromium keeps
  the sequential-focus starting point), and declare `wrapped` only on returning to the first
  stop or after two consecutive `<body>` states.

### Real runs (2026-12-02, Gemini 3.5 Flash-Lite primary; overrides `LLM_NUM_RETRIES=0`, `LLM_RATE_LIMIT_RETRIES=1`, `MAX_SCAN_SECONDS=600`) _(M3, 2026-12-02)_
- **61 new requests in total, all served by Gemini Flash-Lite.** No fallbacks, no 503s, no
  daily-quota errors. Groq and OpenRouter served 0 new requests; the Milestone 2 detection
  cassettes, recorded on Groq, were replayed.
- **Requests per run:**
  - `llm-check --only gemini`: 2
  - fixture 01: 4 + 3 + 2 (re-recorded twice after prompt changes)
  - fixture 02: 9 (the run hit the honesty-gate bug below) + 1
  - fixture 03: 3
  - fixture 04: 4 + 1
  - fixture 06: 7
  - fixture 07: 10
  - mini-site, 2 pages: 3
  - W3C BAD, unrecorded: 12
- **Findings fixed during the runs:**
  - The Honesty Critic's explanation quoted "fully accessible", and the gate failed the scan.
    Now critic quotes are neutralized, and a gate failure withholds the AI text instead of
    failing the scan.
  - Numbers in page URLs were rejected as unsupported.
  - axe left `style=""` in the diff's before-HTML.
  - The Critic copied whole claim lines as ids.
  - "out of 100" was rejected.
  - `label-content-name-mismatch` had no fix plan.
- **Cassettes:** 57, secret-scanned (0 findings). Unused recordings from superseded runs were
  pruned (including the old auditor validation-retry cassette).
- **W3C BAD "before" home, `--pages 1`, unrecorded:** exit 0, 12 requests, 64k tokens.
  - 39 evidence items in 9 clusters, 8 selected.
  - Verified: `html-has-lang` and `select-name`. Score 18 → 49.
  - Needs a human:
    - alt text (Vision accuracy)
    - link names: axe 7 → 0, but the cluster includes a link-text judgment
    - contrast: 4 → 2, and axe needs review on the rest
    - focus removal (the Fix Author declined; see known issues)
    - two landmark clusters (template change)
  - Honesty Critic passed; no banned phrases.

### Deferred _(M3, 2026-12-02)_
- Persisting clusters, proposals, verifications, the report and scores to Postgres →
  Milestone 4 (the tables already exist).

### DoD and real run (2026-12-02, `scripts/dod_m4.sh`) _(M4, 2026-12-02)_
- Stack: api + worker + local redis + fixtures; Supabase cloud (pooler, Storage). The DoD worker
  replays cassettes (`LLM_CASSETTE_MODE=replay`, model `gemini/recorded`, like `--smoke`).
- `curl -XPOST /api/scans` (fixture 01, 1 page) → 201 queued, position 1. SSE: 72
  `scan_event` frames from `scan.started` to `scan.finished`, then `end: completed`;
  `Last-Event-ID: 10` resumed at id 11. Results: completed, score 31 → 96, 3 verified + 1
  needs human, AI report (critic 1 pass), 8 signed evidence URLs (first fetched: 200 image/png);
  without the slug → 404.
- Rate limit: fixtures 03 and 04 → 201 (3 new scans counted), the next new URL → 429
  `rate_limited`, Retry-After 3519. 03 and 04 completed in ~39 s each.
- **Measured Redis commands** (local Redis, `INFO commandstats` over the run): ~100 commands
  for 3 scans + 4 rate-limit checks + health checks. Rate limiting accounts for 26, so
  **~24 commands per scan** (enqueue, claim, in-progress lock, result, cleanup). Polling cost is
  separate (one `ZRANGEBYSCORE` per poll while idle). Upstash budget at 15 s polling: ~177K idle
  + ~30 per scan → ~10K scans/month before the 500K cap.
- **Real-LLM end-to-end via the API** (fixture 01 `?e2e=real-llm`, 1 page; worker with
  `LLM_NUM_RETRIES=0`, `LLM_RATE_LIMIT_RETRIES=1`, `MAX_LLM_REQUESTS_PER_SCAN=20`,
  `MAX_SCAN_SECONDS=600`): completed in 51 s, **7 requests** (keyboard navigator, screen
  reader simulator, auditor, triage lead, fix author, reporter, honesty critic; all Gemini
  3.5 Flash-Lite, no fallback, no retries), 11,201 tokens, score 31 → 96, 2 verified + 1 needs
  human (label/name mismatch), AI report, 0 banned phrases, no quota or budget events.
- Smoke evals after the milestone: unchanged (fix_verified_rate 0.625 / verifiable 0.833,
  false_verify_rate 0.0, honesty_violations 0, expectation_match 1.0, 22 replayed requests).

### Manual DoD (left to the owner) _(M5, 2026-12-02/03)_
1. **GitHub login → dashboard → sign out.** `docker compose up -d web api worker`, open
   http://localhost:3000, "Sign in with GitHub", approve; you land back on the page you started
   from, the header shows "Your scans" and "Sign out". Run a scan (it is stored under your
   account; up to 15 pages), open "Your scans": the scan is listed with a share link. "Sign out"
   returns to `/` with "You are signed out."; `/dashboard` then shows the sign-in prompt.
   (Supabase Redirect URLs already include `http://localhost:3000/**`.)
2. **Hot reload.** With `web` running, edit a visible string (e.g. the hero sentence in
   `apps/web/app/page.tsx`), save, and watch the browser update within ~2–4 s without a reload.
- Manual DoD result (2026-12-03): GitHub login, dashboard, sign out and Docker hot reload all
  passed (owner). Screenshots of the main pages (light and dark) and each result tab are in
  `docs/screenshots/`.
