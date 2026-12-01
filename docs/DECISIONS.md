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

### Free-tier limits
To be confirmed at account setup (Gemini, Groq, Cerebras, Supabase, Upstash, Langfuse, backend host).
