#!/usr/bin/env bash
# Seed the landing page's example scans (GET /api/examples) in DEV: fixtures 01/03/04, 1 page
# each (the scans with matching cassettes; the mini-site's crawl-planner cassette no longer
# matches). LLM responses are REPLAYED: no provider is called, no quota is used. Rows are saved
# with `--example`. Run from the repo root (Git Bash):
#   bash scripts/seed_examples.sh
# Writes to the database in .env (scans, events, results, evidence). Day 6 replaces these with
# real example sites. Re-running adds newer rows; /api/examples shows the newest per URL.
set -euo pipefail
export MSYS_NO_PATHCONV=1
REPLAY=(-e LLM_CASSETTE_MODE=replay -e LLM_PRIMARY_MODEL=gemini/recorded -e LLM_FALLBACK_MODELS=
        -e LLM_VISION_MODEL= -e LLM_VISION_FALLBACK_MODELS=)
seed() {  # url pages
  echo "== example: $1 ($2 page(s))"
  docker compose run --rm "${REPLAY[@]}" api \
    uv run python -m janus.cli scan "$1" --pages "$2" --example --quiet | tail -n 3
}
docker compose up -d api fixtures >/dev/null 2>&1
seed http://fixtures:8080/01-form-labels.html 1
seed http://fixtures:8080/03-focus-trap-modal.html 1
seed http://fixtures:8080/04-div-button-images.html 1
echo "== /api/examples"
curl -s "${API:-http://localhost:8000}/api/examples" | python -c "
import json,sys
for s in json.load(sys.stdin): print(s['status'], s['score_before'], '->', s['score_after'], s['start_url'], s['share_slug'])"
