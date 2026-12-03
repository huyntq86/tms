# Runbook triển khai & vận hành

## Môi trường

Dev → Staging → UAT → Production. Mỗi môi trường có `deploy/.env` riêng (không commit), DB riêng.

## Triển khai lần đầu (staging/production)

```bash
git clone https://github.com/huyntq86/tms.git /opt/dapms && cd /opt/dapms/deploy
cp .env.example .env && vi .env            # đặt SECRET_KEY, JWT_SECRET, mật khẩu DB, SERVER_NAME
mkdir -p certs certbot                     # đặt fullchain.pem / privkey.pem (Let's Encrypt hoặc chứng chỉ công ty)
docker compose --env-file .env up -d --build
docker compose exec api flask --app wsgi create-admin --username admin
```

Service `migrate` chạy `flask db upgrade` trước khi `api` khởi động. DB không publish port.

Chỉ dùng trên staging, không chạy trên production: `docker compose exec api flask --app wsgi seed-demo`.

## Cập nhật phiên bản

```bash
cd /opt/dapms && git pull
./deploy/scripts/backup.sh                 # luôn backup trước migration
cd deploy && docker compose --env-file .env up -d --build
```

Rollback ứng dụng: `git checkout <tag cũ>` rồi `up -d --build`. Migration phải tương thích ngược ít nhất 1 phiên bản
(thêm cột nullable trước, xóa cột ở bản sau). Nếu cần quay DB: `flask db downgrade <rev>` hoặc restore từ backup.

### Nâng cấp lên v0.2

- Migration `0002` thêm ~30 bảng mới (đơn hàng, chuyến, ca, tạm ứng, chi phí, lương v2) – không sửa dữ liệu cũ.
  Kỳ lương cũ giữ cách tính `QTY`; kỳ mới theo cấu hình `payroll.default_mode`.
- Thêm volume `uploads` (ảnh chứng từ) và service `scheduler` (chạy `flask run-alerts` mỗi 15 phút).
- Reverse proxy phải cho phép upload ≥ 10 MB: `client_max_body_size 12m;` trong server block của DAPMS.
- Tài khoản mới theo vai trò: Điều độ (DISPATCHER), Trưởng ca (SHIFT_LEAD), Thủ quỹ (CASHIER) – tạo ở Web Admin › Tài khoản.

### Nâng cấp lên v0.3 (Nhân sự, kế hoạch & công việc)

```bash
cd /opt/dapms && git pull
cd deploy && docker compose --env-file .env up -d --build   # migrate chạy 0002 -> 0003 rồi api, scheduler khởi động lại
docker compose --env-file .env logs migrate | tail -3          # thấy "Running upgrade 0002 -> 0003"
```

Migration 0003 thêm bảng nhân sự / công việc, cột `payrolls.employer_insurance` và tự tạo hồ sơ nhân sự cho mọi tài xế đã có.
Sau khi nâng cấp: tạo tài khoản vai trò **Nhân sự (HR)**; kế toán kiểm tra *Cấu hình > Bảo hiểm & thuế* (nếu trước đây đã lưu
giảm trừ gia cảnh = 0 hoặc biểu thuế trống thì nhập lại: 15.500.000 / 6.200.000 và biểu 5 bậc); khai lương tối thiểu vùng đúng nơi đăng ký đóng BH.

### Bật nhiều công ty (multi-tenant, console)

Mỗi công ty một database PostgreSQL riêng (`dapms_t_<MST>`), đường dẫn riêng `/t/<MST>/admin` và `/t/<MST>/api/v1`,
khóa ký phiên / token riêng. Console quản trị ở `/console`, cổng đăng nhập chọn công ty theo mã số thuế ở `/`.
Database đang chạy được đăng ký thành công ty đầu tiên – không chuyển, không sửa dữ liệu.

1. Thêm vào `deploy/.env`:
   ```
   MULTI_TENANT=1
   LEGACY_TENANT_TAX_CODE=<MST thật của công ty đang dùng>
   LEGACY_TENANT_NAME=<Tên công ty>
   CONSOLE_ADMIN_USER=console
   CONSOLE_ADMIN_PASSWORD=<mật khẩu mạnh, có chữ và số>
   UPLOAD_DIR=/data/uploads
   COMPOSE_PROFILES=console
   CONSOLE_BIND=<IP private của máy chủ, xem bằng: ip -4 addr>
   CONSOLE_PORT=8020
   ```
   Console chạy ở container `console` riêng, chỉ nghe trên `CONSOLE_BIND:CONSOLE_PORT` và chỉ mở cho IP thuộc
   `CONSOLE_ALLOWED_NETS` (mặc định 10/8, 172.16/12, 192.168/16, 127/8). Tên miền công khai trả 404 cho `/console`.
   Truy cập: `http://<IP private>:8020/console` từ máy trong mạng nội bộ (hoặc qua VPN / `ssh -L 8020:<IP>:8020`).
2. `docker compose --env-file .env up -d --build` – service `migrate` chạy `tenants init`: tạo DB `dapms_console`,
   tạo tài khoản console, đăng ký DB cũ, migration cho mọi công ty.
3. Vào `http://<IP private>:8020/console`, đăng nhập, **Thêm công ty**: nhập MST, tên → hệ thống tạo DB, dựng bảng, tạo tài khoản
   `admin` với mật khẩu tạm (hiện một lần).
4. Người dùng vào `https://<tên miền>/` → nhập MST → đăng nhập. App tài xế bản mới có ô **Mã số thuế công ty**; app cũ
   (không có ô này) vẫn chạy vào công ty `LEGACY_TENANT_TAX_CODE`. Đường dẫn `/admin` cũ tự chuyển sang `/t/<MST>/admin`.

**Tên miền riêng cho từng khách hàng (tự động):**
- Cài một lần trên máy chủ: `sudo /opt/dapms/deploy/scripts/install-domain-agent.sh` (systemd timer
  `dapms-domain-agent` chạy mỗi phút; cài certbot nếu thiếu). Tùy chọn trong `.env`: `CERTBOT_EMAIL`,
  `DAPMS_UPSTREAM` (mặc định `127.0.0.1:8010`), `SERVER_NAME=<tên miền chung>`.
- Từ đó chỉ cần điền *Tên miền riêng* trong console và trỏ bản ghi A của tên miền về IP công khai máy chủ. Agent hỏi
  console (qua cổng console nội bộ, khóa suy ra từ `SECRET_KEY`), gọi `add-domain.sh`: tạo file nginx riêng
  `/etc/nginx/sites-available/dapms-<tên miền>.conf` → `nginx -t` (lỗi thì tự gỡ) → reload → certbot SSL. DNS chưa
  đúng thì thử lại mỗi 2 phút; lỗi SSL thử lại sau 15 phút trở lên. Trạng thái hiện trên console. Bỏ / đổi tên miền
  trong console thì agent tự gỡ cấu hình cũ.
- Mọi công ty dùng chung cổng `127.0.0.1:8010`; ứng dụng phân luồng theo tên miền (Host) hoặc tiền tố `/t/<MST>`.
- Nhật ký agent: `journalctl -u dapms-domain-agent -n 50`. Chạy tay: `sudo add-domain.sh <tên miền>` / `--remove`.

Lệnh tay: `docker compose exec api flask --app wsgi:console_app tenants list|create|init|run-alerts`,
`... console-create-user --username X`. Quên mật khẩu admin của công ty (chế độ một công ty): `docker compose exec api flask --app wsgi set-password --username admin`. Backup (`scripts/backup.sh`) tự sao lưu DB console và DB từng công ty.
Tắt lại chế độ nhiều công ty: đặt `MULTI_TENANT=0` (DB các công ty mới vẫn còn, chỉ không truy cập được).

## Backup / restore (RPO 24h, RTO 4h đề xuất)

```cron
30 2 * * *  cd /opt/dapms/deploy && ./scripts/backup.sh >> /var/log/tms-backup.log 2>&1
*/5 * * * * cd /opt/dapms/deploy && ./scripts/healthcheck.sh >/dev/null
```

- Backup: `pg_dump -Fc` + nén thư mục ảnh `uploads` → mã hóa GPG AES256 → giữ `BACKUP_RETENTION_DAYS` ngày → `rclone` ra ngoài máy chủ (nếu cấu hình).
- Diễn tập hằng tháng (T13): `./scripts/restore_verify.sh <file>` – khôi phục vào DB tạm, so số bản ghi + tổng tiền.
- Khôi phục thật: dừng `api`, `dropdb/createdb`, `pg_restore`, chạy `flask db upgrade`, khởi động lại.

## Giám sát

- `GET /health` (liveness), `GET /ready` (DB). Docker healthcheck dùng `/health`.
- Log JSON một dòng/request kèm `request_id`, `user_id`, `status`, `duration_ms`; không log token, mật khẩu, body.
- `healthcheck.sh` cảnh báo qua `ALERT_WEBHOOK` khi: `/ready` lỗi, đĩa ≥ 85%, không có backup trong 24h, nhiều lỗi 5xx.

## Bảo mật

- Mật khẩu Argon2id; khóa tạm sau `LOGIN_MAX_FAILED` lần sai; Nginx rate-limit `/auth/login` và `/admin/login`.
- Access token 15 phút; refresh token xoay vòng 30 ngày, lưu dạng SHA-256; phát hiện dùng lại → thu hồi phiên.
- Khóa tài khoản / đổi vai trò / đặt lại mật khẩu → thu hồi mọi phiên.
- Web Admin: cookie HttpOnly + SameSite=Lax + Secure (prod), CSRF token cho mọi form POST. Tài xế không đăng nhập web.
- HSTS, X-Frame-Options DENY, nosniff qua Nginx. `create_app('prod')` từ chối khởi động nếu SECRET_KEY còn mặc định.

## Phát hành mobile (app TMS)

- GitHub → **Actions → Build APK → Run workflow** (để mặc định địa chỉ máy chủ, tick *release*): build APK tên **TMS**,
  icon mới, tạo **GitHub Release `v<version trong mobile/pubspec.yaml>`** kèm `TMS-v<version>.apk` + `.sha256`.
  Đẩy tag `v*` cũng tự chạy. Bản mới: tăng `version:` trong `mobile/pubspec.yaml` (ví dụ `0.3.1+4`) rồi chạy lại.
- **Chữ ký cố định (bắt buộc để cập nhật đè, không phải gỡ app):** GitHub → Settings → Secrets and variables →
  Actions → *New repository secret*:
  `ANDROID_KEYSTORE_BASE64` (nội dung file `tms-release.jks.base64.txt`), `ANDROID_KEYSTORE_PASSWORD`,
  `ANDROID_KEY_ALIAS` = `tms`. Không có secrets thì APK ký bằng khóa tạm (cảnh báo vàng trong log build).
  Giữ bản sao file `tms-release.jks` + mật khẩu ở nơi an toàn: mất khóa thì mọi máy phải gỡ app để cài bản mới.
  Không commit `*.jks` (repo công khai).
- Icon nguồn: `mobile/assets/icon/` (`icon.svg`, `icon_fg.svg`, `icon_bg.svg` → PNG 1024 bằng `rsvg-convert`).
- iOS qua tài khoản Apple Developer của khách hàng. Build tay: `--dart-define=API_BASE_URL=https://<domain>`.

## Console: module chức năng & sao lưu từng công ty (0.9)

**Module chức năng** (console → công ty → Module chức năng): bật / tắt riêng từng công ty
Điều độ & chuyến, Ca tài xế & GPS, Chấm công theo ngày, Tiền & chi phí, Lương tài xế, Báo cáo & lãi lỗ,
Nhân sự, Kế hoạch & công việc, Ứng dụng di động. Module tắt: ẩn khỏi menu web / app, trang web báo
"chưa kích hoạt", API trả 403 `MODULE_DISABLED`. Dữ liệu không bị xóa.

**Sao lưu** (console → công ty → Sao lưu & khôi phục): mỗi bản là một tệp `.tar.gz` gồm CSDL (pg_dump) và ảnh chứng từ,
lưu ở volume `backups` (`/data/backups/<MST>/` trong container). Tải về, khôi phục (tự sao lưu trạng thái hiện tại trước,
phải gõ MST xác nhận), xóa. Sao lưu tự động hằng ngày do service `scheduler` chạy (sau `TENANT_BACKUP_HOUR`, mặc định 2h),
giữ `TENANT_BACKUP_KEEP` bản tự động (mặc định 14). Dòng lệnh:

```bash
docker compose --env-file .env exec console flask --app wsgi:console_app tenants backup --tax-code 0315566166
docker compose --env-file .env exec console flask --app wsgi:console_app tenants backup --all
# chép toàn bộ bản sao lưu ra máy chủ (để đồng bộ đi nơi khác)
docker compose --env-file .env cp console:/data/backups ./backups-$(date +%F)
```
