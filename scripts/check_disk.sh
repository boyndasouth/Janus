#!/usr/bin/env bash
# Free space on the Windows C: drive, measured on the HOST (Git Bash), never inside a container
# (a container only sees Docker's virtual disk). Exits 1 when free space is below the minimum.
#   bash scripts/check_disk.sh [MIN_MB]     # default 1536 (1.5 GB)
# Run before `npm ci` and before every `docker build` / `docker compose build`.
set -euo pipefail
MIN_MB=${1:-1536}
free_kb=$(df -k /c 2>/dev/null | awk 'NR==2 {print $4}')
if [ -z "${free_kb:-}" ]; then
  free_kb=$(powershell.exe -NoProfile -Command "[math]::Floor((Get-PSDrive C).Free / 1KB)" | tr -d '\r')
fi
free_mb=$((free_kb / 1024))
echo "C: free: ${free_mb} MB (minimum ${MIN_MB} MB)"
if [ "$free_mb" -lt "$MIN_MB" ]; then
  echo "STOP: less than ${MIN_MB} MB free on C:" >&2
  exit 1
fi
