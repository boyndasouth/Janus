# Decisions log

Deviations from SPEC.md, approved dependencies, pinned versions, and why.

## 2026-12-01 — Milestone 1

### Pinned versions (checked against PyPI / npm / MCR on 2026-12-01)
| Component | Version | Why pinned |
|---|---|---|
| Base image | `mcr.microsoft.com/playwright/python:v1.65.2-noble` | Ubuntu 24.04 ships Python 3.12 (SPEC §5) with browsers preinstalled |
| playwright (py) | `==1.65.2` | must exactly match the browsers in the base image |
| uv | `ghcr.io/astral-sh/uv:0.11.33` | matches dev machine |
| axe-core | 4.14.1 (vendored `curbcut/vendor/axe.min.js`) | via `scripts/vendor_axe.py`, sha512-verified against npm |
| pydantic | `>=2.12,<2.13` | **crewai 1.15.47 requires `pydantic<2.13`** (latest is 2.14.4) |
| httpx | `>=0.28.1,<0.29` | **crewai 1.15.47 requires `httpx~=0.28.1`** (latest is 0.29.0) |
| litellm (Day 2) | 1.105.x | `crewai[litellm]` extra pins `>=1.105.3,<1.105.4` (latest 1.111.1) |

### Approved dependencies not listed in SPEC §5
- Runtime: `pydantic-settings` (config), `httpx` (robots/sitemap fetch, SSRF-checked redirects),
  `pyyaml` (aria snapshot parsing, fixtures/expected.yaml), `tldextract` (registrable domain via
  bundled Public Suffix List; network refresh disabled), `pillow` (focus-indicator pixel diff),
  `uvicorn` (ASGI server).
- Dev: `pytest`, `pytest-asyncio`, `ruff`, `pyright`, `types-pyyaml`.

### Deviations / interpretations
- **Aria snapshot API.** `page.accessibility` no longer exists. Playwright 1.65 exposes
  `Page.aria_snapshot()` / `Locator.aria_snapshot(*, boxes, depth, mode: "ai"|"default", timeout)`
  returning a YAML **string**. We use `mode="default"` and parse it.
- **SSRF + Playwright routing.** Playwright's route handler is called only for the *first* URL of a
  redirect chain, does not see service-worker requests, and `page.route` misses a popup's first
  request. Mitigations: context-level `route`, `service_workers="block"`, `route_web_socket` abort,
  main-document redirect chain pre-resolved hop by hop with httpx, and every response's
  `server_addr()` audited. Residual risk: DNS rebinding between our resolution and Chromium's —
  candidate hardening is `--host-resolver-rules` pinning or an egress proxy (Milestone 4/7).
- **Dev/test SSRF allowlist.** SPEC allows ports 80/443 only, which blocks local fixture servers.
  `SSRF_DEV_ALLOW_HOSTS` (empty by default) exempts named hosts; set only by tests and compose dev.
- **axe tags.** WCAG 2.1 AA tags (`wcag2a,wcag2aa,wcag21a,wcag21aa`) plus best-practice rules.
  Best-practice findings (`heading-order`, `region`, …) carry `best_practice: true` and no WCAG SC,
  so nothing gets a made-up success criterion.
- **expected.yaml.** One `fixtures/expected.yaml` keyed by page file name.
- **Typecheck.** pyright (strict) rather than mypy.
- **CLI.** Day 1 adds `python -m curbcut.cli raw <url>`; `scan` arrives in Milestone 2.
- **RLS + share links.** RLS cannot see a slug carried in a URL, so `anon` gets no table access;
  the API (service role) enforces owner/slug access. Owners can select their own rows directly.
- **Frontend (Day 5 note).** TypeScript is now 7.0 (Go-native); verify Next 16 / typescript-eslint
  support then, otherwise pin TS 5.x. Tailwind 4 is CSS-configured.
- **arq** 0.28.0 (2026-04) is in maintenance mode and requires redis-py <6. Acceptable for MVP.
- **Locking.** `uv lock` runs inside a container (`ghcr.io/astral-sh/uv`) — host uv hit TLS
  connection resets on this machine.

- **robots.txt.** Own RFC 9309 matcher (`tools/robots.py`) instead of `urllib.robotparser`,
  which lacks `*`/`$` wildcards. Exact product-token group match (`curbcutbot`), longest match
  wins, Allow wins ties, 4xx = allow all, 5xx/unreachable = disallow all.
- **Registrable domain.** tldextract with `include_psl_private_domains=True` so
  `alice.github.io` and `bob.github.io` are different sites; bundled PSL snapshot only.
- **SSRF IP policy.** `ipaddress.is_global` semantics: all of 6to4 (`2002::/16`) and Teredo
  (`2001::/32`) are rejected, not just the embedded-private forms. Conservative by design.
- **Accessibility severity honesty.** Aria and keyboard findings carry `confidence`:
  `violation` / `candidate` / `best_practice`. Skipped heading levels and missing `main` are
  best practice (no SC); generic link text is a 2.4.4 *candidate* (context may satisfy it).
- **axe `label` rule** accepts a non-empty placeholder as a label; placeholder-only inputs are
  therefore an LLM-judgment item (3.3.2), not a deterministic finding.
- **Focus visibility.** Pixel diff (Pillow) of the padded element box focused vs blurred.
  If a script re-focuses the element after blur, the result is `unknown`, not `invisible`.
  Fixtures show 0 px for removed outlines vs 330–640 px for real rings (threshold 10).
- **emit_event** is `async` from Day 1 so the Milestone 2 Postgres sink doesn't change callers.
- **Container dev loop.** `UV_NO_SYNC=1` in the image: the project is installed editable at the
  bind-mounted `/app`, so `uv run` must not re-sync (which needed network on every call).
- **Migrations check.** `docker compose --profile tools run --rm migrations-check` applies
  migrations to Postgres 16 with a Supabase `auth` stub and asserts the RLS model. Applying to
  the real project is done via the Supabase SQL editor (no Supabase CLI dependency).

### Free-tier limits
To be confirmed at account setup (Gemini, Groq, Cerebras, Supabase, Upstash, Langfuse, backend host).
