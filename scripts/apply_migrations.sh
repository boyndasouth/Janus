#!/bin/sh
# Apply supabase/migrations/*.sql to $DATABASE_URL (the Supabase project), each file once, in
# order, each in its own transaction. Applied versions are recorded in
# janus_meta.schema_migrations (a schema PostgREST does not expose). Idempotent.
#   docker compose --profile tools run --rm migrate
set -eu
export PGOPTIONS="-c client_min_messages=warning"
: "${DATABASE_URL:?DATABASE_URL is not set}"
q() { psql "$DATABASE_URL" -X -v ON_ERROR_STOP=1 -q "$@"; }

q -c "create schema if not exists janus_meta" \
  -c "revoke all on schema janus_meta from public" \
  -c "create table if not exists janus_meta.schema_migrations (
        version text primary key, applied_at timestamptz not null default now())"

for f in /supabase/migrations/*.sql; do
  v=$(basename "$f" .sql)
  if [ "$(q -At -c "select 1 from janus_meta.schema_migrations where version = '$v'")" = 1 ]; then
    echo "already applied: $v"
    continue
  fi
  echo "applying: $v"
  q -1 -f "$f" -c "insert into janus_meta.schema_migrations (version) values ('$v')"
done
echo MIGRATE_OK
