#!/usr/bin/env bash
# Restore drill: prove backup_postgres.sh + restore_postgres.sh actually work.
#
#   1. start the Compose postgres service
#   2. migrate (alembic upgrade heads) and seed a sentinel row
#   3. backup via scripts/backup_postgres.sh
#   4. restore into a scratch database (sootak_drill) via restore_postgres.sh
#   5. verify the sentinel row exists in the scratch DB
#   6. tear everything down (volumes removed)
#
# Used by the restore-drill CI job; safe to run locally (uses Compose
# project volumes, removed at the end unless KEEP_UP=1).
set -euo pipefail
cd "$(dirname "$0")/.."

export POSTGRES_DSN="${POSTGRES_DSN:-postgresql+asyncpg://postgres:postgres@localhost:5432/sootak}"

cleanup() {
  if [ "${KEEP_UP:-0}" != "1" ]; then
    docker compose down -v --remove-orphans >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

echo "==> starting postgres"
docker compose up -d postgres
for _ in $(seq 1 30); do
  if docker compose exec -T postgres pg_isready -U postgres >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

echo "==> migrating"
uv run alembic upgrade heads

echo "==> seeding sentinel row"
docker compose exec -T postgres psql -U postgres -d sootak -v ON_ERROR_STOP=1 -c \
  "INSERT INTO users (id, preferred_language, is_active, welcome_credits_granted)
   VALUES ('drill-sentinel', 'fa', true, false)
   ON CONFLICT (id) DO NOTHING;"

echo "==> backup"
./scripts/backup_postgres.sh
dump="$(ls -t backups/postgres-*.dump | head -1)"
echo "dump: ${dump}"

echo "==> restore into scratch database"
docker compose exec -T postgres psql -U postgres -d sootak -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE IF EXISTS sootak_drill;" -c "CREATE DATABASE sootak_drill;"
TARGET_DB=sootak_drill CONFIRM_RESTORE=1 ./scripts/restore_postgres.sh "$dump"

echo "==> verifying sentinel in scratch database"
count="$(docker compose exec -T postgres psql -U postgres -d sootak_drill -t -A \
  -c "SELECT count(*) FROM users WHERE id = 'drill-sentinel';")"
if [ "$count" != "1" ]; then
  echo "DRILL FAILED: expected sentinel count 1, got '${count}'" >&2
  exit 1
fi
echo "RESTORE DRILL OK (sentinel restored from ${dump})"
