#!/usr/bin/env bash
# Burn CPU for a while at the lowest priority, then exit (docs/DEPLOY.md, "Idle reclaim protection").
# Installed on the VM as /usr/local/bin/janus-keepalive-load and run hourly by a systemd timer.
#   KEEPALIVE_SECONDS=20 janus-keepalive-load     # short test run
# - one burner per CPU, `nice -n 19`, bounded by `timeout` (default 900 s, hard cap 960 s);
# - touches no disk, network or container: it hashes /dev/zero;
# - safe to run twice: a second run exits at once while the first is running;
# - logs one line per run (stdout, so the journal has it); it contains no secrets.
set -euo pipefail

secs="${KEEPALIVE_SECONDS:-900}"
if ! [[ "$secs" =~ ^[0-9]+$ ]] || (( secs < 1 || secs > 960 )); then
  echo "janus-keepalive-load: KEEPALIVE_SECONDS must be a whole number from 1 to 960" >&2
  exit 2
fi
cores="$(nproc)"

lock="${KEEPALIVE_LOCK:-/tmp/janus-keepalive-load.lock}"
exec 9>"$lock"
if ! flock -n 9; then
  echo "janus-keepalive-load: already running, skipped"
  exit 0
fi

pids=()
status=1
log_run() { echo "janus-keepalive-load: burned ${cores} core(s) for up to ${secs}s, exit ${status}"; }
stop_children() { if ((${#pids[@]})); then kill "${pids[@]}" 2>/dev/null || true; fi; }
trap 'stop_children; log_run' EXIT
trap 'status=143; exit 143' TERM INT

for ((i = 0; i < cores; i++)); do
  timeout -k 5 "$secs" nice -n 19 sha256sum /dev/zero >/dev/null &
  pids+=("$!")
done

status=0
for pid in "${pids[@]}"; do
  rc=0
  wait "$pid" || rc=$?
  # 124 is `timeout` reaching its limit: the normal way for a run to end
  if (( rc != 0 && rc != 124 )); then status=$rc; fi
done
