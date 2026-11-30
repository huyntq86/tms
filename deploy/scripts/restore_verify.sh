#!/usr/bin/env bash
# M10-03 / T13: khôi phục thử một bản backup vào DB tạm và đối chiếu số bản ghi + tổng tiền với DB đang chạy.
# Dùng: ./scripts/restore_verify.sh /var/backups/tms/tms_20261130_023000.dump.gpg
# Lưu ý: nếu DB đang chạy có ghi mới sau thời điểm backup, chênh lệch là bình thường —
# nên chạy ngay sau backup hoặc trên môi trường staging.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; source .env; set +a

FILE="${1:?Cần đường dẫn file backup}"
TMPDB="tms_restore_check"
PSQL=(docker compose exec -T db psql -U "$POSTGRES_USER" -v ON_ERROR_STOP=1 -At)

"${PSQL[@]}" -d postgres -c "DROP DATABASE IF EXISTS $TMPDB" >/dev/null
"${PSQL[@]}" -d postgres -c "CREATE DATABASE $TMPDB" >/dev/null
gpg --batch --quiet --pinentry-mode loopback --passphrase "$BACKUP_PASSPHRASE" -d "$FILE" \
  | docker compose exec -T db pg_restore -U "$POSTGRES_USER" -d "$TMPDB" --no-owner --exit-on-error

read -r -d '' CHECK_SQL <<'SQL' || true
SELECT 'attendances', count(*)::text FROM attendances
UNION ALL SELECT 'attendance_details', count(*)::text FROM attendance_details
UNION ALL SELECT 'payrolls_current', count(*)::text FROM payrolls WHERE is_current
UNION ALL SELECT 'payroll_total_closed', coalesce(sum(p.total_amount),0)::text
          FROM payrolls p JOIN payroll_periods pp ON pp.id = p.period_id WHERE p.is_current AND pp.status = 'CLOSED'
UNION ALL SELECT 'detail_amount_total', coalesce(sum(amount),0)::text FROM attendance_details
UNION ALL SELECT 'pricing_rules', count(*)::text FROM pricing_rules
UNION ALL SELECT 'audit_logs', count(*)::text FROM audit_logs
ORDER BY 1;
SQL

SRC=$("${PSQL[@]}" -d "$POSTGRES_DB" -c "$CHECK_SQL")
DST=$("${PSQL[@]}" -d "$TMPDB" -c "$CHECK_SQL")
echo "== Nguồn ==";   echo "$SRC"
echo "== Khôi phục =="; echo "$DST"
"${PSQL[@]}" -d postgres -c "DROP DATABASE $TMPDB" >/dev/null

if [[ "$SRC" == "$DST" ]]; then
  echo "[restore] KHỚP – khôi phục thử thành công"
else
  echo "[restore] CHÊNH LỆCH – kiểm tra lại (có thể do dữ liệu ghi sau thời điểm backup)"; exit 2
fi
