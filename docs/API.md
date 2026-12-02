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

## v0.2 – Điều độ, ca, tiền (bổ sung)

Mã lỗi mới: `NOT_AVAILABLE` (tài xế/xe/romooc không khả dụng: chưa vào ca, giấy tờ hết hạn, đang sửa), `CONSENT_REQUIRED`,
`LEG_ORDER`, `PHOTO_REQUIRED`, `NO_OPEN_SHIFT`, `OVER_LIMIT`, `ADVANCE_LIMIT`, `INVOICE_DUPLICATE`, `IMPORT_HAS_ERRORS`,
`DUTY_OVERLAP`.

### Danh mục khai báo (CRUD chung)

`GET /res/{name}` · `GET /res/{name}/meta` · `POST /res/{name}` · `PATCH /res/{name}/{id}` · `DELETE /res/{name}/{id}` (nếu cho phép xóa).
`name` ∈ `customers, partners, shipping-lines, locations, trailers, documents, maintenances, expense-categories,
allowance-types, trip-rates, surcharge-rules, salary-profiles, driver-allowances`. `meta` trả danh sách trường để dựng form.

### Điều độ

| Method | Path | Quyền | Ghi chú |
| --- | --- | --- | --- |
| GET/POST | `/orders` | DISPATCH | Đơn Booking/Bill/nội địa (`kind` EXPORT/IMPORT/DOMESTIC) |
| GET/PATCH | `/orders/{id}` | DISPATCH | Kèm danh sách container |
| POST | `/orders/{id}/cancel` | DISPATCH | `{reason}` |
| POST | `/orders/{id}/containers` | DISPATCH | Số cont kiểm tra ISO 6346 |
| PATCH | `/containers/{id}` | DISPATCH | |
| POST | `/orders/{id}/trips` | DISPATCH | Tạo chuyến theo mẫu chặng (`per_container`, `leg_types`) |
| POST | `/orders/import?commit=1` | DISPATCH | multipart `file` .xlsx; không `commit` = kiểm tra trước |
| GET | `/trips` | theo phạm vi | Bảng điều độ: `status, driver_id, order_id, date_from, date_to, q, period_id` |
| POST | `/trips` | DISPATCH | Chuyến tùy chỉnh `{order_id, container_ids, legs:[{leg_type, location_id}]}` |
| GET/PATCH | `/trips/{id}` | | Chi tiết + sự kiện + ảnh |
| POST | `/trips/{id}/{action}` | | `assign, unassign, outsource, accept, reject, skip-leg, reassign, cancel, approve, revoke, override, pay-line` |
| GET | `/trips/{id}/pay-preview` | TRIP_APPROVE | Tiền chuyến dự tính + `missing` |
| GET | `/availability` | DISPATCH | Tài xế trong ca, xe, vấn đề khả dụng |
| GET | `/shifts` · POST `/shifts/{id}/review` · `/shifts/{id}/force-close` | SHIFT_REVIEW | |
| GET | `/tracking/live` · `/tracking/path?trip_id=|shift_id=` | TRACK_VIEW | |
| GET | `/dashboard/dispatch` | | Số chuyến theo trạng thái, tài xế rảnh, cắt máng sắp tới |
| GET/PATCH | `/settings` | SETTINGS | Cấu hình nghiệp vụ (key → value) |
| POST | `/attachments` · GET `/attachments/{id}` | | Upload ảnh JPG/PNG/WEBP/PDF ≤ 8 MB (multipart `file`) |

### App tài xế

| Method | Path | Ghi chú |
| --- | --- | --- |
| GET | `/me/summary` | Ca, lệnh đang chạy, chuyến tháng, dư tạm ứng, thông báo chưa đọc |
| GET | `/me/shift` · `/me/shift/options` | Ca hiện tại, xe/romooc chọn được |
| POST | `/me/shift/check-in` | **Bắt buộc** `Idempotency-Key`; `{vehicle_id, trailer_id, lat, lng, accuracy_m, mock_location, odo, checklist, photo_ids, consent}` |
| POST | `/me/shift/check-out` | Không cho khi còn chuyến đang chạy |
| POST | `/me/locations` | `{points:[{lat,lng,at,accuracy_m}]}` – chỉ nhận khi đang trong ca |
| GET | `/me/trips?active=1` | |
| POST | `/me/trips/{id}/milestone` | `{leg_id, action: ARRIVE|DONE, lat, lng, client_at, photo_ids, container_no, seal_no, note}` – hỗ trợ `Idempotency-Key` (offline) |
| POST | `/me/trips/{id}/incident` | `{kind, note, photo_ids}` |
| GET | `/me/ledger` · `/me/payslips` · `/me/notifications` · POST `/me/notifications/read` | |
| GET | `/expense-categories` | |

### Tiền

| Method | Path | Quyền | Ghi chú |
| --- | --- | --- | --- |
| GET/POST | `/advances` | tài xế / ADV_APPROVE | Hạn mức duyệt theo cấu hình `advance.limit_*` |
| POST | `/advances/{id}/approve|reject|pay|cancel` | ADV_APPROVE / CASH | Không tự duyệt của mình |
| GET/POST | `/expenses` | tài xế / EXPENSE_REVIEW | VAT tự tách; trùng (số HĐ + MST) → 409 |
| POST | `/expenses/{id}/approve|reject` | EXPENSE_REVIEW | |
| GET/POST | `/settlements` | SETTLEMENT | Giải trừ `{driver_id, expense_ids, resolution: CARRY|CASH|PAYROLL}` |
| GET | `/ledger/{driver_id}` · POST `/ledger/{driver_id}/cash` | CASH | `direction` REFUND / PAYOUT |
| GET/POST | `/pay-items` · POST `/pay-items/{id}/approve|reject` | PAYITEM_* | Thưởng / phạt / cộng / trừ |
| GET/POST | `/leaves` · POST `/leaves/{id}/approve|reject` | LEAVE_APPROVE | |
| POST | `/payroll-periods/{id}/mode` | PERIOD_MANAGE | `QTY` (v0.1) / `TRIP` (chuyến + ca), chỉ trước khi tổng hợp |
| GET | `/payrolls/{id}/lines` | | Dòng phiếu lương v0.2 |
| GET | `/payroll-periods/{id}/bank-file` | REPORT_EXPORT | File chuyển khoản (kỳ đã chốt) |
| GET | `/reports/customer-cost?customer_id=` · `/reports/trip-margin` · `/reports/driver-performance` · `/reports/ledger` | REPORT_VIEW | |

## v0.3 – Nhân sự, công việc, kế hoạch

| Method | Path | Quyền | Ghi chú |
| --- | --- | --- | --- |
| GET | `/hr/employees?status=&q=` | HR_VIEW | Hồ sơ nhân sự (gồm cả tài xế – mỗi tài xế tự có 1 hồ sơ) |
| PUT | `/hr/timesheets/{period_id}/{employee_id}` | HR_MANAGE | `{work_days, paid_leave_days, unpaid_leave_days, ot_normal_hours, ot_weekend_hours, ot_holiday_hours, note}` |
| POST | `/hr/pay-items` · `/hr/pay-items/{id}/approve|reject` | HR_PAYROLL / người chốt hoặc kế toán khác | Thưởng / phạt nhân viên, không tự duyệt |
| POST | `/hr/payroll/{period_id}/calculate` | HR_PAYROLL | Tạo lần tính mới, bản cũ thôi hiệu lực; kỳ đã chốt → 409 |
| GET | `/hr/payroll/{period_id}` | HR_PAYROLL / HR_VIEW | Danh sách phiếu lương hiện hành |
| GET | `/hr/payslips/{id}` | HR hoặc chính chủ | Có `lines` (BASE, OT, ALLOWANCE, ITEM, INSURANCE, TAX, ROUND, EMPLOYER) |
| GET | `/hr/reports/insurance/{period_id}` | HR_PAYROLL / HR_VIEW | BH phần NLĐ + công ty, gồm tài xế |
| GET | `/me/payslips-all` | mọi người dùng | Phiếu lương nhân viên + phiếu lương tài xế của chính mình |
| GET/POST | `/tasks?scope=mine|created|all&status=active|DONE` | mọi người dùng (`all` cần TASK_MANAGE) | `{title, due_at, start_at, remind_minutes, repeat: NONE|DAILY|WEEKLY|MONTHLY, priority, category, assignee_id}` |
| PATCH | `/tasks/{id}` · POST `/tasks/{id}/status` | người giao / TASK_MANAGE; người phụ trách đổi trạng thái | `status`: IN_PROGRESS / DONE / CANCELLED |
| GET | `/plan?days=` | mọi người dùng | Các mốc trong X ngày tới theo quyền (chuyến, cắt máng, lưu bãi, giấy tờ, HĐ, thử việc, kỳ lương, việc) |

Thay đổi v0.3 ở luồng cũ: nhận lệnh cần đang trong ca (`NO_OPEN_SHIFT`, tắt bằng `dispatch.require_shift_to_accept`); giao lệnh chặn xe/romooc đang dùng ở ca khác, giới hạn `dispatch.max_active_trips`; điều độ báo mốc thay tài xế phải ghi lý do; check-out tự trả các lệnh chưa chạy về `PLANNED`; `POST /shifts/{id}/force-close` nhận thêm `at` (mặc định = hoạt động cuối của tài xế).

## Nhiều công ty (MULTI_TENANT=1)

- Mọi đường dẫn API của một công ty có tiền tố `/t/<MST>`: ví dụ `POST /t/0312345678/api/v1/auth/login`.
  Token và phiên chỉ có hiệu lực trong công ty đã cấp.
- `GET /api/v1/tenants/<MST>` (không cần đăng nhập): `{tax_code, name, short_name, base_path, api_base}`;
  404 `TENANT_NOT_FOUND`, 403 `TENANT_SUSPENDED`.
- Gọi `/api/v1/...` không tiền tố: vào công ty `LEGACY_TENANT_TAX_CODE` (tương thích app cũ); không cấu hình thì 404.
- Công ty tạm khóa: mọi request trả 403 `TENANT_403`; MST chưa đăng ký: 404 `TENANT_404`.
- URL ảnh chứng từ (`url` trong attachment) đã gồm tiền tố công ty.

## App di động: menu và trang web trong app (0.5)

| Phương thức | Đường dẫn | Ghi chú |
|---|---|---|
| GET | `/api/v1/me/menu` | Menu trang quản trị web theo quyền: `[{key, label, section, path}]`. Tài xế: rỗng |
| POST | `/api/v1/auth/web-ticket` | `{next, browser}` → `{url}`: vé dùng chung phiên app, sống 60 giây; mở `url` để vào trang web đã đăng nhập |
| GET | `/admin/sso?t=…&next=…` | Đổi vé lấy phiên web. Không có `browser=1` thì ẩn thanh menu bên (chế độ trong app) |
| GET | `/api/v1/res` | Danh mục khai báo được xem, kèm `can_edit` |
| GET | `/api/v1/res/<tên>/meta` | Thêm `options` cho trường liên kết, `list`, `default`, `can_edit`, `searchable` |

Đăng xuất trên app thu hồi phiên, trang web mở trong app cũng hết hiệu lực theo.

## Giải trừ chi phí tài xế (0.6)

Chi phí có 2 loại chứng từ (`has_invoice`):

- **Có hóa đơn** (`true`): tài xế bắt buộc nhập `invoice_no` và đính kèm ảnh / PDF hóa đơn (`photo_ids`). Kế toán đối chiếu rồi duyệt.
- **Ngoài hóa đơn** (`false`): bắt buộc `note` (nội dung, lý do); chứng từ liên quan đính kèm nếu có. `mgr_status = PENDING` → quản lý (vai trò Quản lý, Chốt kỳ) duyệt: `POST /api/v1/expenses/<id>/mgr-approve | mgr-reject {note}`. Kế toán chỉ duyệt được sau khi quản lý duyệt.
- App cũ không gửi `has_invoice`: có số hóa đơn = có hóa đơn, không có = ngoài hóa đơn.

Phiếu đề nghị giải trừ (tài xế lập):

| Phương thức | Đường dẫn | Ghi chú |
|---|---|---|
| POST | `/api/v1/me/settlement-requests` | `{trip_id?, expense_ids?, requested_total?, container_nos?, note?, photo_ids?}`; chỉ `trip_id` = gom mọi khoản chưa giải trừ của chuyến |
| GET | `/api/v1/settlement-requests` | Tài xế: phiếu của mình; kế toán / quản lý: theo phạm vi |
| GET | `/api/v1/settlement-requests/<id>` | Kèm các khoản, tổng đề nghị / kê khai / có HĐ / ngoài HĐ / hợp lệ, chênh lệch |
| POST | `/api/v1/settlement-requests/<id>/cancel` | Tài xế hủy khi đang chờ |
| POST | `/api/v1/settlement-requests/<id>/return` | Kế toán trả lại `{note}`: gỡ các khoản để lập lại |
| POST | `/api/v1/settlement-requests/<id>/settle` | Kế toán giải trừ các khoản hợp lệ `{resolution: CARRY / CASH / PAYROLL, note}` |
| POST | `/api/v1/me/trips/<id>/containers/<container_id>` | Tài xế cập nhật số cont / seal (quét camera) kèm ảnh |
| GET | `/api/v1/me/trips/<id>/expenses` | Chi phí của chuyến, tổng theo loại, có HĐ / ngoài HĐ, khoản chưa lập phiếu, các phiếu đề nghị |

Web: **Tiền → Đề nghị giải trừ** (danh sách, đối chiếu từng khoản, giải trừ / trả lại, in phiếu).

## Điều độ một bước, lãi lỗ, bảng giá theo km / tải trọng (0.7)

| Phương thức | Đường dẫn | Ghi chú |
|---|---|---|
| POST | `/api/v1/dispatch/quick` | `{kind, ref_no, customer_id, containers:[{size_type, qty, container_no, weight_kg}], shipping_line_id, vessel, cutoff_cy, empty_return_deadline, storage_deadline, loc_a_id, loc_b_id, loc_c_id, planned_start, per_container, driver_id, vehicle_id, trailer_id, force, distance_km, note}` → đơn + chuyến + giao tài xế; `problems` = lý do chưa giao được |
| GET | `/api/v1/reports/profit?date_from&date_to&customer_id` | Doanh thu / tiền chuyến TX / thuê ngoài / chi phí (đã duyệt, chờ duyệt) / lãi lỗ từng chuyến, theo ngày, tổng. Quyền `report.profit` (Kế toán, Chốt kỳ, Quản lý) |

Bảng giá chuyến (`/api/v1/res/trip-rates`) thêm `km_from`, `km_to`, `weight_from_kg`, `weight_to_kg` (bậc, "đến" không gồm) và đơn vị `PER_TON`. Chuyến không nhập km: tự ước tính từ tọa độ các điểm × `route.road_factor` (mặc định 1,3) nếu bật `route.auto_distance`.

Web: **Điều độ → Lệnh điều độ mới** (`/admin/dispatch/new`), **Lương & báo cáo → Lãi lỗ chuyến** (`/admin/profit`, tải Excel), ô doanh thu / chi phí / lãi lỗ hôm nay trên Tổng quan.
