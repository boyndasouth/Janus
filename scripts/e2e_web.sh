#!/usr/bin/env bash
# Browser e2e + axe tests of the web app (apps/api/tests_e2e) against the compose stack.
# Run from the repo root (Git Bash):   bash scripts/e2e_web.sh [pytest args]
#
# - The worker REPLAYS recorded LLM responses (fixtures 01/03/04 have cassettes): no provider is
#   called, no quota is used.
# - The API runs with SCAN_CACHE_HOURS=0 so each run's scan is new (the 24 h cache would hand
#   back an earlier finished scan instead of a live one); restored to the default on exit.
# - The local rate-limit keys are cleared first (the last test spends the anonymous allowance).
# - Writes to the Supabase project in .env (scans, events, results, evidence), like dod_m4.sh.
set -euo pipefail
export MSYS_NO_PATHCONV=1
# --no-deps on every `run`: starting `api` as a dependency would recreate it with the default
# cache window.
say() { printf '\n== %s\n' "$*"; }

drained() {  # no scan queued or running (so the real-LLM worker inherits nothing)
  curl -sf http://localhost:8000/api/queue | python -c     "import json,sys; d=json.load(sys.stdin); sys.exit(0 if d['queued'] + d['running'] == 0 else 1)"
}

restore() {
  # let the replaying worker finish what the tests queued before the normal worker returns
  for _ in $(seq 100); do drained && break; sleep 3; done
  drained || echo "WARNING: scans still queued or running; the normal worker is NOT restarted" >&2
  docker rm -f janus-e2e-worker >/dev/null 2>&1 || true
  drained || return 0
  docker compose up -d worker >/dev/null 2>&1 || true
  docker compose up -d api >/dev/null 2>&1 || true   # back to the default cache window
}
trap restore EXIT

say "stack (api without the scan cache, replaying worker, web)"
SCAN_CACHE_HOURS=0 docker compose up -d api redis fixtures web >/dev/null 2>&1
docker compose stop worker >/dev/null 2>&1 || true
docker compose rm -f worker >/dev/null 2>&1 || true
docker rm -f janus-e2e-worker >/dev/null 2>&1 || true
docker compose run -d --no-deps --name janus-e2e-worker \
  -e LLM_CASSETTE_MODE=replay -e LLM_PRIMARY_MODEL=gemini/recorded -e LLM_FALLBACK_MODELS= \
  -e LLM_VISION_MODEL= -e LLM_VISION_FALLBACK_MODELS= worker >/dev/null
for _ in $(seq 60); do curl -sf http://localhost:8000/healthz >/dev/null && break; sleep 1; done
for _ in $(seq 120); do curl -sf -o /dev/null http://localhost:3000/ && break; sleep 2; done
docker compose exec -T redis sh -c 'redis-cli --scan --pattern "janus:rl:*" | xargs -r redis-cli del' >/dev/null

say "warm up the dev server (compile every route once)"
for path in / /how-it-works /bot /dashboard /r/warm-up "/scan/00000000-0000-0000-0000-000000000000?slug=x" \
            "/scan/00000000-0000-0000-0000-000000000000/compare?with=x"; do
  curl -s -o /dev/null --max-time 180 "http://localhost:3000$path" || true
done

# Review screenshots: SCREENSHOT_DIR=docs/screenshots/inspection bash scripts/e2e_web.sh -k screenshots
shots=()
if [ -n "${SCREENSHOT_DIR:-}" ]; then
  mkdir -p "$SCREENSHOT_DIR"
  shots=(-e SCREENSHOT_DIR=/shots -v "$(cd "$SCREENSHOT_DIR" && pwd -W 2>/dev/null || pwd):/shots")
fi

say "pytest tests_e2e"
docker compose run --rm --no-deps -e E2E_WEB=1 "${shots[@]}" api uv run pytest tests_e2e -p no:cacheprovider "$@"
