#!/bin/sh
# Apply supabase/migrations/*.sql to a throwaway Postgres (with a Supabase auth stub) and run
# the RLS assertions. Runs inside the `migrations-check` compose service:
#   docker compose --profile tools run --rm migrations-check
set -eu
PGDATA=/tmp/pgdata
su postgres -c "initdb -D $PGDATA -A trust >/dev/null"
su postgres -c "pg_ctl -D $PGDATA -o '-c listen_addresses=' -w start >/dev/null"
run() { su postgres -c "psql -v ON_ERROR_STOP=1 -q -f $1"; }
run /supabase/tests/auth_stub.sql
for f in /supabase/migrations/*.sql; do
  echo "applying $(basename "$f")"
  run "$f"
done
run /supabase/tests/rls_check.sql
su postgres -c "pg_ctl -D $PGDATA -w stop >/dev/null"
echo MIGRATIONS_OK
