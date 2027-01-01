#!/usr/bin/env bash
# Restore a Postgres backup produced by scripts/backup_postgres.sh.
#
#   CONFIRM_RESTORE=1 ./scripts/restore_postgres.sh backups/postgres-<ts>.dump
#
# WARNING: pg_restore --clean --if-exists DROPS existing billing tables in
# the target database before restoring. The destination guard refuses to
# run unless CONFIRM_RESTORE=1 is set explicitly.
set -euo pipefail
cd "$(dirname "$0")/.."

dump="${1:-}"
if [ -z "$dump" ] || [ ! -f "$dump" ]; then
  echo "usage: CONFIRM_RESTORE=1 $0 <backup.dump>" >&2
  exit 2
fi
if [ "${CONFIRM_RESTORE:-}" != "1" ]; then
  echo "refusing to restore without CONFIRM_RESTORE=1 (this drops existing tables)" >&2
  exit 2
fi

target_db="${TARGET_DB:-sootak}"
docker compose exec -T postgres pg_restore -U postgres -d "$target_db" --clean --if-exists < "$dump"
echo "restored ${dump} into ${target_db}"
