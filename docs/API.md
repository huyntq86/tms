# API v1 – DAPMS

Prefix `/api/v1`, JSON UTF-8, `Authorization: Bearer <access_token>`. Phân trang `?page=&limit=` →
`{items, page, limit, total}`. Tiền trả về dạng **chuỗi số** VND (`"450000"`) để client không làm tròn sai.

## Lỗi chuẩn

```json
{"error": {"code": "PRICE_NOT_FOUND", "message": "...", "field_errors": {"quantity": ["..."]}, "request_id": "a1b2..."}}
```

| HTTP | Ý nghĩa | Mã thường gặp |
| --- | --- | --- |
| 401 | Chưa xác thực / token hết hạn / phiên bị thu hồi | `TOKEN_EXPIRED`, `SESSION_REVOKED`, `ACCOUNT_LOCKED`, `INVALID_CREDENTIALS` |
| 403 | Thiếu quyền | `FORBIDDEN` |
| 404 | Không tồn tại **hoặc ngoài phạm vi dữ liệu** (không lộ dữ liệu người khác) | `NOT_FOUND` |
| 409 | Xung đột trạng thái / version / trùng | `VERSION_CONFLICT`, `INVALID_STATE`, `PERIOD_CLOSED`, `PRICE_OVERLAP`, `PRICE_IN_USE`, `PENDING_RECORDS`, `NEEDS_RECALC`, `PAYROLL_MISMATCH`, `ALREADY_CHECKED_IN`, `IDEMPOTENCY_KEY_REUSED` |
| 422 | Dữ liệu không hợp lệ | `VALIDATION_ERROR`, `REASON_REQUIRED`, `PRICE_NOT_FOUND`, `NO_DETAILS` |

Mọi response có header `X-Request-ID` (correlation ID, cũng ghi vào audit log).

## Idempotency (BR13)

`POST /attendances/check-in` **bắt buộc** `Idempotency-Key`; `POST /attendances/{id}/details` và `/submit` hỗ trợ tùy chọn.
Cùng key + cùng payload → trả lại đúng response cũ (header `Idempotent-Replayed: true`); cùng key khác payload → 409.

## Danh sách endpoint

| Method | Path | Quyền | Ghi chú |
| --- | --- | --- | --- |
| POST | /auth/login | – | `{username, password}` → access (15') + refresh (30 ngày) |
| POST | /auth/refresh | – | Xoay vòng refresh; dùng lại token cũ → thu hồi cả phiên |
| POST | /auth/logout | đăng nhập | Thu hồi phiên |
| GET | /auth/me, /drivers/me | đăng nhập | Hồ sơ + xe mặc định hôm nay |
| POST | /auth/change-password | đăng nhập | |
| GET/POST/PATCH | /users, /users/{id} | Admin | `POST /users/{id}/status {status: LOCKED/ACTIVE}`, `POST /users/{id}/reset-password` |
| GET/POST | /teams | Admin | Đội – phạm vi của Quản lý |
| GET/POST/PATCH | /drivers, /drivers/{id} | Admin (xem: theo phạm vi) | Mã tài xế duy nhất, không xóa |
| GET/POST/PATCH | /vehicles, /vehicles/{id} | Admin | Biển số chuẩn hóa chống trùng |
| GET/POST/PATCH | /assignments, /assignments/{id} | Admin | Không chồng lấn; tự đóng phân bổ đang mở |
| GET/POST/PATCH | /work-types, /areas | xem: mọi vai trò; sửa: Admin/Kế toán | Ngừng dùng thay vì xóa |
| GET/POST/PATCH/DELETE | /pricing-rules | xem: mọi vai trò; sửa: Kế toán | `[from, to)`; giá đã dùng chỉ được kết thúc hiệu lực |
| GET | /pricing-rules/lookup?work_type_id&area_id&date | mọi vai trò | Giá hiệu lực theo ngày |
| POST | /attendances/check-in | Tài xế | `{vehicle_id?, reason?, note?}`; ngày do server xác định |
| GET | /attendances/today | Tài xế | |
| GET | /attendances/history?month=YYYY-MM&status&driver_id&period_id | theo phạm vi | |
| GET | /attendances/{id} | theo phạm vi | Kèm chi tiết + lịch sử duyệt |
| PATCH | /attendances/{id}/vehicle | Tài xế | Đổi xe khi còn Nháp/Trả lại |
| POST | /attendances/{id}/details | Tài xế | `{work_type_id, area_id, quantity}` – **không nhận giá/thành tiền** |
| PATCH/DELETE | /details/{id} | Tài xế | Chỉ khi Nháp/Trả lại |
| POST | /attendances/{id}/submit | Tài xế | `{version}` |
| GET | /approvals/queue?period_id&status&team_id | Quản lý (phạm vi đội) | |
| POST | /attendances/{id}/approve, /reject, /revoke | Quản lý; revoke: Kế toán | reject/revoke bắt buộc `reason` |
| GET | /payroll-periods/{id}/anomalies | Quản lý/Kế toán | Thiếu giá, nghi trùng, chung xe, chưa duyệt, đổi xe, SL lớn |
| GET/POST | /payroll-periods | xem: nhiều vai trò; tạo: Kế toán | Duy nhất năm-tháng |
| GET | /payroll-periods/{id} | | Kèm tồn đọng và tổng |
| POST | /payroll-periods/{id}/calculate | Kế toán | Tạo lần tính mới, thay thế bản nháp cũ |
| POST | /payroll-periods/{id}/approve | Người chốt kỳ | `{version}` |
| POST | /payroll-periods/{id}/close | Người chốt kỳ | `{version}`; transaction, khóa công |
| GET | /payroll-periods/{id}/export | Kế toán/Người chốt | XLSX: TongHop + ChiTiet |
| GET | /payrolls?period_id&driver_id&all_runs | Kế toán/Người chốt | |
| GET | /payrolls/me, /payrolls/me/summary?month | Tài xế | Tạm tính vs đã duyệt vs đã chốt |
| GET | /payrolls/{id} | theo phạm vi | Chi tiết snapshot |
| GET/POST | /payroll-adjustments | Kế toán tạo | `{driver_id, source_period_id (đã chốt), target_period_id (chưa chốt), amount (có dấu), reason}` |
| POST | /payroll-adjustments/{id}/approve, /reject | Người chốt (khác người tạo) | |
| GET | /reports/attendance?date_from&date_to&group_by&format=xlsx | Báo cáo | group_by: day, month, driver, work_type, area (kết hợp bằng dấu phẩy) |
| POST | /imports/{work_types,areas,vehicles,drivers}?commit=1 | Admin/Kế toán | multipart `file`; không commit = xem trước lỗi từng dòng |
| GET | /audit-logs | Admin | |

Ngoài API: `GET /health` (liveness), `GET /ready` (kiểm tra DB).

## Ví dụ (SRS mục 8)

```http
POST /api/v1/attendances/1001/details
{"work_type_id": 1, "area_id": 2, "quantity": 3}

201 Created
{"id": 5001, "quantity": 3, "unit_price": "150000", "amount": "450000", "currency": "VND",
 "price_missing": false, "attendance_version": 3, ...}
```
