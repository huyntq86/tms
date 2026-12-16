# Bí mật triển khai (không đưa lên git)

Thư mục này được gắn vào container `api` và `scheduler` tại `/run/tms-secrets` (chỉ đọc).

- `firebase-service-account.json` – khóa tài khoản dịch vụ Firebase để gửi thông báo đẩy về app tài xế.
  Lấy tại Firebase Console → ⚙ Project settings → Service accounts → **Generate new private key**.
  Sau khi đặt file: `chmod 644 firebase-service-account.json` rồi `docker compose --env-file .env up -d`.
