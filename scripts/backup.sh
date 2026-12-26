#!/usr/bin/env bash
# Nightly production Postgres backup with local rotation and optional off-host sync.
# Usage: CHEAPCHOP_BACKUP_RSYNC='user@host:/path' scripts/backup.sh
set -euo pipefail

CHEAPCHOP_DIR="${CHEAPCHOP_DIR:-/opt/cheapchops}"
BACKUP_DIR="${CHEAPCHOP_BACKUP_DIR:-$HOME/cheapchop-backups}"
RETAIN_DAYS="${CHEAPCHOP_BACKUP_RETAIN_DAYS:-14}"
STAMP="$(date +%Y%m%d-%H%M%S)"
DUMP="$BACKUP_DIR/cheapchop-$STAMP.sql.gz"

mkdir -p "$BACKUP_DIR"
cd "$CHEAPCHOP_DIR"
docker compose -f docker-compose.prod.yml exec -T db \
  pg_dump --clean --if-exists -U cheapchop cheapchop | gzip > "$DUMP.tmp"
mv "$DUMP.tmp" "$DUMP"
find "$BACKUP_DIR" -name 'cheapchop-*.sql.gz' -mtime +"$RETAIN_DAYS" -delete

if [ -n "${CHEAPCHOP_BACKUP_RSYNC:-}" ]; then
  rsync -a --delete "$BACKUP_DIR/" "$CHEAPCHOP_BACKUP_RSYNC/"
fi
echo "Backup written: $DUMP"
