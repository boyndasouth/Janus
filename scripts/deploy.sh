#!/usr/bin/env bash
# Deploy (or roll back) the backend on the VM.
#   cd /opt/janus && bash scripts/deploy.sh [git-ref]    # default: origin/main
# Builds the arm64 image on the VM, restarts the stack and waits for /healthz to report the
# database and Redis as ok. Migrations are a separate, manual step (docs/DEPLOY.md §2.5).
set -euo pipefail
cd "$(dirname "$0")/.."

ref="${1:-origin/main}"
[[ -f .env.prod ]] || { echo ".env.prod is missing (copy .env.prod.example)" >&2; exit 1; }
[[ "$(stat -c %a .env.prod)" == "600" ]] || { echo ".env.prod must be chmod 600" >&2; exit 1; }
host="$(grep -E '^JANUS_HOST=' .env.prod | cut -d= -f2-)"
[[ -n "$host" ]] || { echo "JANUS_HOST is empty in .env.prod" >&2; exit 1; }

git fetch --quiet origin
git checkout --quiet --detach "$ref"
echo "deploying $(git rev-parse --short HEAD) to https://$host"

compose=(docker compose -f compose.prod.yml --env-file .env.prod)
"${compose[@]}" build
"${compose[@]}" up -d --remove-orphans

for _ in $(seq 1 24); do
  body="$(curl -fsS --max-time 5 "https://$host/healthz" 2>/dev/null || true)"
  if [[ "$body" == *'"db":"ok"'* && "$body" == *'"redis":"ok"'* ]]; then
    echo "healthy: $body"
    docker image prune -f >/dev/null
    exit 0
  fi
  sleep 5
done
echo "not healthy after 120 s; last /healthz: ${body:-no answer}" >&2
"${compose[@]}" ps >&2
exit 1
