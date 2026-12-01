#!/usr/bin/env bash
# M10-03: backup PostgreSQL hằng ngày, mã hóa, giữ N ngày, đồng bộ ra ngoài máy chủ.
# Cron gợi ý (02:30 hằng ngày):  30 2 * * * cd /opt/dapms/deploy && ./scripts/backup.sh >> /var/log/tms-backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; source .env; set +a

STAMP=$(date +%Y%m%d_%H%M%S)
mkdir -p "$BACKUP_DIR"
OUT="$BACKUP_DIR/tms_${STAMP}.dump.gpg"

alert() {
  echo "[backup] FAILED: $1" >&2
  if [[ -n "${ALERT_WEBHOOK:-}" ]]; then
    curl -fsS -X POST -H 'Content-Type: application/json' \
      -d "{\"text\":\"[DAPMS] Backup thất bại $(hostname) ${STAMP}: $1\"}" "$ALERT_WEBHOOK" || true
  fi
}
trap 'alert "line $LINENO"' ERR

# DB chính + (khi chạy nhiều công ty) DB console và DB từng công ty, mỗi DB một file
DBS="$POSTGRES_DB"
if [[ "${MULTI_TENANT:-0}" == "1" ]]; then
  DBS="$DBS $(docker compose exec -T db psql -U "$POSTGRES_USER" -d postgres -Atc \
    "SELECT datname FROM pg_database WHERE datname LIKE 'dapms_t_%' OR datname = 'dapms_console' ORDER BY 1" | tr -d '\r' | tr '\n' ' ')"
fi
for DB in $DBS; do
  F="$BACKUP_DIR/tms_${STAMP}_${DB}.dump.gpg"
  [[ "$DB" == "$POSTGRES_DB" ]] && F="$OUT"
  docker compose exec -T db pg_dump -U "$POSTGRES_USER" -d "$DB" -Fc --no-owner \
    | gpg --batch --yes --pinentry-mode loopback --passphrase "$BACKUP_PASSPHRASE" --symmetric --cipher-algo AES256 -o "$F"
  # Kiểm tra file hợp lệ (giải mã + đọc mục lục)
  gpg --batch --quiet --pinentry-mode loopback --passphrase "$BACKUP_PASSPHRASE" -d "$F" \
    | docker compose exec -T db pg_restore -l >/dev/null
  sha256sum "$F" > "$F.sha256"
  if [[ -n "${BACKUP_REMOTE:-}" && "$F" != "$OUT" ]]; then rclone copy "$F" "$BACKUP_REMOTE/" && rclone copy "$F.sha256" "$BACKUP_REMOTE/"; fi
done

# Ảnh chứng từ (EIR, hóa đơn) trong volume uploads
FILES="$BACKUP_DIR/tms_${STAMP}.uploads.tgz.gpg"
docker compose exec -T api tar -C /data -czf - uploads \
  | gpg --batch --yes --pinentry-mode loopback --passphrase "$BACKUP_PASSPHRASE" --symmetric --cipher-algo AES256 -o "$FILES"

find "$BACKUP_DIR" -name 'tms_*.gpg*' -mtime +"${BACKUP_RETENTION_DAYS:-30}" -delete

if [[ -n "${BACKUP_REMOTE:-}" ]]; then
  rclone copy "$OUT" "$BACKUP_REMOTE/" && rclone copy "$OUT.sha256" "$BACKUP_REMOTE/" && rclone copy "$FILES" "$BACKUP_REMOTE/"
fi
echo "[backup] OK $OUT ($(du -h "$OUT" | cut -f1))"
