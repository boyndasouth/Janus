#!/usr/bin/env bash
# Checks against the deployed API (docs/DEPLOY.md §7). Free by default:
#   bash scripts/prod_smoke.sh <api-host> <web-origin>
#   e.g. bash scripts/prod_smoke.sh janus-yourname.duckdns.org https://janus.vercel.app
# --rate-limit also checks that a spoofed X-Forwarded-For can't dodge the anonymous limit.
# It starts 3 real scans of example.com
# (about 20 LLM requests): run it once per deploy at most.
set -uo pipefail
host="${1:?api host}"; origin="${2:?web origin, e.g. https://janus.vercel.app}"
api="https://$host"
fail=0
ok() { echo "  ok   $*"; }
bad() { echo "  FAIL $*"; fail=1; }

echo "== /healthz"
body="$(curl -fsS --max-time 10 "$api/healthz" || true)"
[[ "$body" == *'"db":"ok"'* && "$body" == *'"redis":"ok"'* ]] && ok "$body" || bad "healthz: ${body:-no answer}"

echo "== HTTPS only (port 80 redirects)"
code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://$host/healthz")"
[[ "$code" == 301 || "$code" == 308 ]] && ok "http → https ($code)" || bad "http answered $code"

echo "== SSRF: targets on the VM's network are rejected (422), no rate-limit cost"
for target in \
  "http://169.254.169.254/opc/v2/instance/" "http://169.254.169.254/latest/meta-data/" \
  "http://redis:6379/" "http://api:8000/healthz" "http://caddy/" "http://10.0.0.1/" \
  "http://127.0.0.1/" "http://localhost:8000/" "http://[::1]/" "http://0.0.0.0/" \
  "http://[fd00::1]/" "http://100.64.0.1/" "file:///etc/passwd"; do
  out="$(curl -s -w ' %{http_code}' --max-time 15 -H 'Content-Type: application/json' \
    -d "{\"url\": \"$target\"}" "$api/api/scans")"
  code="${out##* }"
  [[ "$code" == 422 ]] && ok "$target → 422" || bad "$target → $code ${out% *}"
done

echo "== CORS"
allowed="$(curl -s -o /dev/null -D - -X OPTIONS --max-time 10 -H "Origin: $origin" \
  -H 'Access-Control-Request-Method: POST' "$api/api/scans" | grep -i '^access-control-allow-origin' || true)"
[[ "$allowed" == *"$origin"* ]] && ok "web origin allowed" || bad "web origin not allowed: ${allowed:-none}"
evil="$(curl -s -o /dev/null -D - -X OPTIONS --max-time 10 -H 'Origin: https://evil.example' \
  -H 'Access-Control-Request-Method: POST' "$api/api/scans" | grep -i '^access-control-allow-origin' || true)"
[[ -z "$evil" ]] && ok "other origins get no CORS headers" || bad "evil origin allowed: $evil"

echo "== errors carry no stack traces"
nf="$(curl -s --max-time 10 "$api/api/scans/00000000-0000-0000-0000-000000000000")"
[[ "$nf" == *'"code":"not_found"'* && "$nf" != *Traceback* ]] && ok "404: $nf" || bad "404 body: $nf"

if [[ "${3:-}" == "--rate-limit" ]]; then
  echo "== spoofed X-Forwarded-For does not dodge the anonymous limit (starts 3 real scans)"
  codes=""
  for i in 1 2 3 4; do
    spoof="198.51.100.$((RANDOM % 250 + 1))"
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 -H 'Content-Type: application/json' \
      -H "X-Forwarded-For: $spoof" -d "{\"url\": \"https://example.com/?janus-smoke=$RANDOM$i\"}" \
      "$api/api/scans")"
    codes="$codes $code"
  done
  [[ "$codes" == *" 429" ]] && ok "codes:$codes" || bad "the 4th request was not limited:$codes"
fi

[[ $fail == 0 ]] && echo "all checks passed" || echo "SOME CHECKS FAILED"
exit $fail
