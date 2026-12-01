# CurbCut

An accessibility remediation crew. It audits a live website, writes source-level fixes, **re-tests every fix in a real browser**, and reports honestly on what still needs a human.

> Status: Milestone 1 of 7. The deterministic detection tools work. Agents, API and UI are still to come. See [SPEC.md](SPEC.md).

CurbCut never claims a site is compliant. Automated checks catch only part of accessibility problems, so every report also lists what still needs manual review.

## Try the detection tools (Docker only)

```bash
docker compose up -d --build fixtures
docker compose run --rm api uv run python -m curbcut.cli raw http://fixtures:8080/03-focus-trap-modal.html
docker compose run --rm api uv run pytest
```

## Layout

| Path | What |
|---|---|
| `apps/api/curbcut/tools/` | Deterministic tools: `axe`, `keyboard`, `aria`, `crawl`, `robots`, `browser` |
| `apps/api/curbcut/core/` | Config, SSRF defenses, event emission |
| `fixtures/` | Seeded inaccessible pages + `expected.yaml` |
| `supabase/migrations/` | Postgres schema + RLS |
| `docs/DECISIONS.md` | Versions, deviations from the spec, trade-offs |
