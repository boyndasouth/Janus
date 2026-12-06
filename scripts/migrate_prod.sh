#!/usr/bin/env bash
# Apply supabase/migrations to the PRODUCTION Supabase project (janus-prod), from this PC.
#   bash scripts/migrate_prod.sh [env-file]        # default: .env.prod (untracked)
# Safety:
# - reads DATABASE_URL and SUPABASE_URL only from the prod env file (never .env);
# - refuses unless the database user's project ref (postgres.<ref>) matches SUPABASE_URL's ref,
#   and refuses if that ref is the dev project's (from .env);
# - passes the URL to the container through a temporary 600 file, never on the command line.
# Each migration runs once, in its own transaction (scripts/apply_migrations.sh); re-running is safe.
set -euo pipefail
cd "$(dirname "$0")/.."

env_file="${1:-.env.prod}"
[[ -f "$env_file" ]] || { echo "missing $env_file (copy .env.prod.example and fill it in)" >&2; exit 1; }

value() { grep -E "^$1=" "$2" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '\r' || true; }
url="$(value DATABASE_URL "$env_file")"
supabase_url="$(value SUPABASE_URL "$env_file")"
[[ -n "$url" && "$url" != *"<"* ]] || { echo "DATABASE_URL is not filled in $env_file" >&2; exit 1; }
[[ -n "$supabase_url" && "$supabase_url" != *"<"* ]] || { echo "SUPABASE_URL is not filled in $env_file" >&2; exit 1; }

ref_of_url() { sed -E 's#^[a-z]+://postgres\.([a-z0-9]+):.*#\1#;t;s#.*##' <<<"$1"; }
ref_of_supabase() { sed -E 's#^https://([a-z0-9]+)\.supabase\.co/?$#\1#;t;s#.*##' <<<"$1"; }
db_ref="$(ref_of_url "$url")"
prod_ref="$(ref_of_supabase "$supabase_url")"
dev_ref="$(ref_of_url "$(value DATABASE_URL .env)")"

[[ -n "$db_ref" ]] || { echo "DATABASE_URL must be the session pooler URL (user postgres.<ref>, port 5432)" >&2; exit 1; }
[[ "$db_ref" == "$prod_ref" ]] || { echo "DATABASE_URL is for project $db_ref but SUPABASE_URL is $prod_ref: refusing" >&2; exit 1; }
[[ "$db_ref" != "$dev_ref" ]] || { echo "DATABASE_URL points at the DEV project ($dev_ref): refusing" >&2; exit 1; }
[[ "$url" == *":5432/"* ]] || { echo "use the session pooler (port 5432), not the transaction pooler" >&2; exit 1; }

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
chmod 600 "$tmp"
printf 'DATABASE_URL=%s\n' "$url" > "$tmp"

# Git Bash on Windows: Docker needs the Windows form of the temp path (path conversion is off
# below so the volume mounts pass through unchanged).
env_path="$tmp"
if command -v cygpath >/dev/null 2>&1; then env_path="$(cygpath -w "$tmp")"; fi

echo "migrating production project: $prod_ref"
MSYS_NO_PATHCONV=1 docker run --rm --env-file "$env_path" \
  -v "$PWD/supabase:/supabase:ro" -v "$PWD/scripts:/scripts:ro" \
  postgres:17 sh /scripts/apply_migrations.sh
