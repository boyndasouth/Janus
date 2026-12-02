#!/bin/sh
# Init script for the `test-db` compose service: Supabase auth stub + all migrations.
# Runs once from /docker-entrypoint-initdb.d when the (tmpfs) data directory is empty.
set -eu
psql -v ON_ERROR_STOP=1 -q -U postgres -f /supabase/tests/auth_stub.sql
for f in /supabase/migrations/*.sql; do
  echo "test-db: applying $(basename "$f")"
  psql -v ON_ERROR_STOP=1 -q -U postgres -f "$f"
done
