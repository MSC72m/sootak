#!/usr/bin/env bash
# Backup Postgres (custom-format dump) from the Compose postgres service.
#
#   ./scripts/backup_postgres.sh              # -> backups/postgres-<ts>.dump
#   BACKUP_RETENTION_DAYS=30 ./scripts/backup_postgres.sh
#
# MinIO objects (raw audio + chunks) are backed up separately on a schedule:
#   docker compose exec minio mc mirror local/voice-messages ./backups/minio-$(date +%F)
# Dumps older than BACKUP_RETENTION_DAYS (default 14) are pruned locally.
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p backups
stamp="$(date +%Y%m%d-%H%M%S)"
out="backups/postgres-${stamp}.dump"

docker compose exec -T postgres pg_dump -U postgres -d sootak -Fc > "$out"
echo "wrote ${out} ($(du -h "$out" | cut -f1))"

retention="${BACKUP_RETENTION_DAYS:-14}"
find backups -name 'postgres-*.dump' -type f -mtime "+${retention}" -print -delete
