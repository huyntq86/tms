#!/usr/bin/env bash
# Thêm tên miền riêng của một khách hàng vào nginx trên máy chủ + cấp SSL Let's Encrypt.
#
#   sudo ./add-domain.sh tms.congtya.vn [email-nhan-thong-bao-ssl]
#   sudo ./add-domain.sh --remove tms.congtya.vn
#
# Bình thường KHÔNG cần chạy tay: dapms-domain-agent (install-domain-agent.sh) tự gọi script này khi khai tên miền
# trong console. Mã thoát: 0 xong, 2 lỗi SSL, 3 DNS chưa trỏ về, 1 lỗi khác.
# Script chỉ tạo MỘT file riêng /etc/nginx/sites-available/dapms-<tên miền>.conf, kiểm tra `nginx -t` trước khi
# reload, lỗi thì tự gỡ file vừa tạo -> không ảnh hưởng các website khác trên máy chủ.
#
# Biến môi trường tùy chọn: DAPMS_UPSTREAM (mặc định 127.0.0.1:8010 – cổng api DAPMS), CERTBOT_EMAIL.
set -euo pipefail

UPSTREAM="${DAPMS_UPSTREAM:-127.0.0.1:8010}"
AVAIL=/etc/nginx/sites-available
ENABLED=/etc/nginx/sites-enabled

die() { echo "LỖI: $*" >&2; exit 1; }
[[ $EUID -eq 0 ]] || die "chạy bằng sudo"

if [[ "${1:-}" == "--remove" ]]; then
  D="${2:-}"; [[ -n "$D" ]] || die "thiếu tên miền"
  rm -f "$ENABLED/dapms-$D.conf" "$AVAIL/dapms-$D.conf"
  nginx -t && systemctl reload nginx
  echo "Đã gỡ $D khỏi nginx (chứng chỉ vẫn giữ trong /etc/letsencrypt, xóa bằng: certbot delete --cert-name $D)"
  exit 0
fi

D="$(echo "${1:-}" | tr 'A-Z' 'a-z' | sed -E 's#^[a-z]+://##; s#/.*$##; s#:.*$##')"
EMAIL="${2:-${CERTBOT_EMAIL:-}}"
[[ "$D" =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$ ]] || die "tên miền không hợp lệ: '${1:-}'"
command -v nginx >/dev/null || die "máy chủ chưa có nginx"
[[ -d "$AVAIL" && -d "$ENABLED" ]] || die "không thấy $AVAIL / $ENABLED (nginx không dùng sites-available?)"
CONF="$AVAIL/dapms-$D.conf"

# 1. DNS phải trỏ về máy chủ này
PUB_IP="$(curl -fsS4 --max-time 5 https://api.ipify.org || true)"
DNS_IP="$(getent ahostsv4 "$D" | awk 'NR==1{print $1}' || true)"
echo "Tên miền: $D  ->  DNS: ${DNS_IP:-chưa có}   |   IP công khai máy chủ: ${PUB_IP:-không xác định}"
if [[ -z "$DNS_IP" ]]; then
  echo "Tên miền chưa có bản ghi A. Trỏ $D về ${PUB_IP:-IP máy chủ} (DNS có thể mất 5–30 phút)." >&2
  exit 3
fi
if [[ -n "$PUB_IP" && "$DNS_IP" != "$PUB_IP" ]]; then
  echo "CẢNH BÁO: DNS ($DNS_IP) khác IP máy chủ ($PUB_IP) – nếu không dùng Cloudflare/proxy thì cấp SSL sẽ thất bại."
fi
curl -fsS --max-time 5 "http://$UPSTREAM/health" >/dev/null || die "không gọi được DAPMS ở $UPSTREAM (đặt DAPMS_UPSTREAM nếu cổng khác)"

# 2. Khối server HTTP (certbot sẽ thêm HTTPS + chuyển hướng)
if [[ -f "$CONF" ]]; then
  echo "Đã có $CONF – giữ nguyên, chỉ kiểm tra lại SSL."
else
  cat > "$CONF" <<EOF
# DAPMS / TMS – tên miền riêng của khách hàng (tạo bởi add-domain.sh $(date +%F))
server {
    listen 80;
    listen [::]:80;
    server_name $D;

    client_max_body_size 12m;

    location / {
        proxy_pass http://$UPSTREAM;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_read_timeout 120s;
    }
}
EOF
  ln -sf "$CONF" "$ENABLED/dapms-$D.conf"
  if ! nginx -t 2>/tmp/nginx-t.log; then
    cat /tmp/nginx-t.log
    rm -f "$ENABLED/dapms-$D.conf" "$CONF"
    die "cấu hình nginx lỗi – đã gỡ file vừa tạo, các website khác không bị ảnh hưởng"
  fi
  systemctl reload nginx
  echo "Đã thêm $D vào nginx (HTTP)."
fi

# 3. SSL
if ! command -v certbot >/dev/null; then
  echo "Cài certbot..."
  apt-get update -qq && apt-get install -y -qq certbot python3-certbot-nginx
fi
ARGS=(--nginx -d "$D" --non-interactive --agree-tos --redirect --keep-until-expiring)
if [[ -n "$EMAIL" ]]; then ARGS+=(-m "$EMAIL"); else ARGS+=(--register-unsafely-without-email); fi
if certbot "${ARGS[@]}"; then
  nginx -t && systemctl reload nginx
  echo
  echo "XONG: https://$D/admin  (gia hạn SSL tự động bằng certbot.timer)"
else
  echo
  echo "Chưa cấp được SSL. Trang vẫn chạy ở http://$D/admin. Kiểm tra DNS rồi chạy lại script này."
  exit 2
fi
