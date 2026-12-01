#!/usr/bin/env bash
# Cài dapms-domain-agent (chạy MỘT lần trên máy chủ): systemd timer mỗi phút đọc console và tự cấu hình
# nginx + SSL cho tên miền riêng của khách hàng. Gỡ: sudo ./install-domain-agent.sh --uninstall
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Chạy bằng sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")" && pwd)"
if [[ "${1:-}" == "--uninstall" ]]; then
  systemctl disable --now dapms-domain-agent.timer 2>/dev/null || true
  rm -f /etc/systemd/system/dapms-domain-agent.{service,timer}
  systemctl daemon-reload
  echo "Đã gỡ dapms-domain-agent (các tên miền đã cấu hình vẫn giữ)"; exit 0
fi
command -v python3 >/dev/null || apt-get install -y -qq python3
command -v nginx >/dev/null || { echo "Máy chủ chưa có nginx" >&2; exit 1; }
command -v certbot >/dev/null || { apt-get update -qq && apt-get install -y -qq certbot python3-certbot-nginx; }
chmod +x "$DIR/add-domain.sh" "$DIR/domain_agent.py"
cat > /etc/systemd/system/dapms-domain-agent.service <<UNIT
[Unit]
Description=DAPMS – cấu hình nginx + SSL cho tên miền riêng của khách hàng
After=network-online.target docker.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 $DIR/domain_agent.py
TimeoutStartSec=900
UNIT
cat > /etc/systemd/system/dapms-domain-agent.timer <<UNIT
[Unit]
Description=Chạy dapms-domain-agent mỗi phút

[Timer]
OnBootSec=1min
OnUnitActiveSec=1min
AccuracySec=10s

[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now dapms-domain-agent.timer
sleep 2
systemctl start dapms-domain-agent.service || true
echo "Đã cài. Xem nhật ký: journalctl -u dapms-domain-agent -n 30 --no-pager"
journalctl -u dapms-domain-agent -n 5 --no-pager || true
