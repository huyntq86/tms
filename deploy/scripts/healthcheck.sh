#!/usr/bin/env bash
# M10-04: giám sát tối thiểu – API readiness, dung lượng đĩa, backup gần nhất. Gửi cảnh báo qua webhook.
# Cron gợi ý: */5 * * * * cd /opt/dapms/deploy && ./scripts/healthcheck.sh
set -uo pipefail
cd "$(dirname "$0")/.."
set -a; source .env; set +a

problems=()
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "https://${SERVER_NAME}/ready" || echo 000)
[[ "$code" == "200" ]] || problems+=("API /ready trả $code")

usage=$(df -P / | awk 'NR==2 {gsub("%","",$5); print $5}')
(( usage < 85 )) || problems+=("Ổ đĩa đã dùng ${usage}%")

latest=$(find "${BACKUP_DIR}" -name 'tms_*.dump.gpg' -mtime -1 2>/dev/null | head -1)
[[ -n "$latest" ]] || problems+=("Không có backup trong 24 giờ qua")

# Tỉ lệ lỗi 5xx trong 5 phút gần nhất từ log ứng dụng
errors=$(docker compose logs --since 5m api 2>/dev/null | grep -c '"status": 5' || true)
(( errors < 20 )) || problems+=("${errors} lỗi 5xx trong 5 phút")

if (( ${#problems[@]} )); then
  msg="[DAPMS] $(hostname): $(IFS='; '; echo "${problems[*]}")"
  echo "$msg"
  [[ -n "${ALERT_WEBHOOK:-}" ]] && curl -fsS -X POST -H 'Content-Type: application/json' -d "{\"text\":\"$msg\"}" "$ALERT_WEBHOOK" >/dev/null
  exit 1
fi
echo "OK"
