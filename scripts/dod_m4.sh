#!/usr/bin/env bash
# Milestone 4 DoD (SPEC §13 Day 4): curl creates a scan, the SSE stream shows live events, and
# the 4th anonymous scan in an hour is rate-limited. Run from the repo root (Git Bash):
#   bash scripts/dod_m4.sh
# Uses the compose stack (api, redis, fixtures) and a worker that REPLAYS recorded LLM
# responses (fixtures 01/03/04 have cassettes): no provider is called, no quota is used.
# Writes to the Supabase project in .env (scans, events, results, evidence screenshots).
set -euo pipefail
API=${API:-http://localhost:8000}
FIX=http://fixtures:8080
say() { printf '\n== %s\n' "$*"; }
json() { python -c "import json,sys; d=json.load(sys.stdin); print($1)"; }

say "stack"
docker compose up -d api redis fixtures >/dev/null 2>&1
docker compose stop worker >/dev/null 2>&1 || true
docker compose rm -f worker >/dev/null 2>&1 || true
docker compose run -d --name janus-dod-worker \
  -e LLM_CASSETTE_MODE=replay -e LLM_PRIMARY_MODEL=gemini/recorded -e LLM_FALLBACK_MODELS= \
  -e LLM_VISION_MODEL= -e LLM_VISION_FALLBACK_MODELS= worker >/dev/null
trap 'docker rm -f janus-dod-worker >/dev/null 2>&1; docker compose up -d worker >/dev/null 2>&1' EXIT
for _ in $(seq 30); do curl -sf "$API/healthz" >/dev/null && break; sleep 1; done
curl -s "$API/healthz"; echo
# Fresh local rate-limit window for this run (dev Redis only) and command counters.
docker compose exec -T redis sh -c 'redis-cli --scan --pattern "janus:rl:*" | xargs -r redis-cli del' >/dev/null
docker compose exec -T redis redis-cli config resetstat >/dev/null

say "1. curl creates a scan (fixture 01, 1 page)"
created=$(curl -s -XPOST "$API/api/scans" -H 'content-type: application/json' \
  -d "{\"url\":\"$FIX/01-form-labels.html\",\"pages\":1}")
echo "$created"
ID=$(echo "$created" | json 'd["scan_id"]'); SLUG=$(echo "$created" | json 'd["share_slug"]')
NEW1=$(echo "$created" | json '0 if d["cached"] else 1')

say "2. SSE: live events until the scan has a final status"
curl -sN --max-time 600 "$API/api/scans/$ID/events?slug=$SLUG" > /tmp/janus-sse.txt || true
grep -c '^event: scan_event' /tmp/janus-sse.txt | sed 's/^/scan_event frames: /'
grep '^data: {"id"' /tmp/janus-sse.txt | python -c "
import json,sys
rows=[json.loads(l[6:]) for l in sys.stdin]
print('first:', rows[0]['type'], '| last:', rows[-1]['type'])
print('types:', sorted({r['type'] for r in rows}))"
grep -A1 '^event: end' /tmp/janus-sse.txt
MID=$(grep '^id: ' /tmp/janus-sse.txt | sed -n '10p' | cut -d' ' -f2)
echo "resume with Last-Event-ID: $MID"
curl -sN --max-time 30 -H "Last-Event-ID: $MID" "$API/api/scans/$ID/events?slug=$SLUG" \
  | grep '^id: ' | head -1 | sed 's/^/  first resumed /'

say "3. results"
curl -s "$API/api/scans/$ID?slug=$SLUG" | json '{k: d[k] for k in ("status","score_before","score_after","tokens_used","error")}'
curl -s "$API/api/scans/$ID/issues?slug=$SLUG" | python -c "
import json,sys,urllib.request
d=json.load(sys.stdin)
for c in d['clusters']:
    v=[p['verification'] for p in c['proposals'] if p['verification']]
    print(f\"  {c['id']:4} {c['status']:15} {c['title'][:60]}\", [x['status'] for x in v])
urls=[u for c in d['clusters'] for p in c['proposals'] if p['verification'] for u in p['verification']['evidence_urls']]
print('  evidence URLs:', len(urls))
if urls:
    with urllib.request.urlopen(urls[0]) as r: print('  first evidence URL:', r.status, r.headers.get('content-type'))"
curl -s "$API/api/scans/$ID/report?slug=$SLUG" | json '{"critic_passes": d["critic_passes"], "origin": d["report"]["origin"], "issues": len(d["report"]["issues"]), "verified_fixes": len(d["report"]["verified_fixes"])}'
curl -s "$API/api/r/$SLUG" | json 'd["id"] == "'"$ID"'"' | sed 's/^/  share link resolves: /'
curl -s -o /dev/null -w '  without slug: %{http_code}\n' "$API/api/scans/$ID"

say "4. rate limit: 3 new anonymous scans per hour, the 4th is refused"
counted=$NEW1
for url in "$FIX/03-focus-trap-modal.html" "$FIX/04-div-button-images.html" \
           "$FIX/01-form-labels.html?dod=$(date +%s)" "$FIX/04-div-button-images.html?dod=$(date +%s)"; do
  code=$(curl -s -o /tmp/janus-post.json -D /tmp/janus-hdr.txt -w '%{http_code}' -XPOST "$API/api/scans" \
    -H 'content-type: application/json' -d "{\"url\":\"$url\",\"pages\":1}")
  if [ "$code" = 201 ]; then counted=$((counted+1)); fi
  echo "  POST ${url#$FIX/} -> $code (new scans counted this hour: $counted)"
  if [ "$code" = 429 ]; then
    cat /tmp/janus-post.json; echo
    grep -i '^retry-after' /tmp/janus-hdr.txt | tr -d '\r'
    [ "$counted" = 3 ] && echo "  PASS: refused as the 4th new anonymous scan" || echo "  FAIL: refused after $counted"
    break
  fi
done
curl -s "$API/api/queue"; echo

say "5. wait for the queued scans, then Redis commands used"
for _ in $(seq 120); do
  q=$(curl -s "$API/api/queue"); [ "$(echo "$q" | json 'd["queued"]+d["running"]')" = 0 ] && break; sleep 5
done
echo "$q"
docker compose exec -T redis redis-cli info commandstats | grep -E '^cmdstat_' | tr -d '\r' \
  | sed -E 's/^cmdstat_([a-z|]+):calls=([0-9]+).*/  \1 \2/'
