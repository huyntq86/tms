# Phân tích SRS/TSD v0.1 và phương án triển khai

Nguồn: `DAPMS_SRS_TSD.docx` (v0.1, 25/11/2026) và `DAPMS_Development_Backlog.xlsx` (53 chức năng, M01–M12).

## 1. Tóm tắt nghiệp vụ

Hệ thống ghi nhận **ngày công + sản lượng container** của tài xế, tự xác định **đơn giá theo loại công × khu vực × ngày làm**,
tổng hợp **tiền công theo kỳ tháng**, duyệt và **chốt kỳ có kiểm soát**. Một backend phục vụ Web Admin và app tài xế.

Luồng chính: Tài xế check-in (xác nhận xe, đổi xe phải có lý do) → nhập nhiều dòng sản lượng → gửi duyệt →
Quản lý duyệt/trả lại → Kế toán tổng hợp kỳ → Người chốt kỳ xác nhận → chốt (khóa dữ liệu) → xuất Excel.
Điều chỉnh sau chốt đi bằng khoản có dấu, tham chiếu kỳ gốc, duyệt riêng.

## 2. Các điểm then chốt và cách hiện thực

| Rủi ro nghiệp vụ / kỹ thuật | Quy tắc | Hiện thực |
| --- | --- | --- |
| Client gửi sai giá / tiền | BR07 | API không nhận `unit_price/amount` (schema `extra=forbid`); service tra giá và tính `qty × price` bằng `Decimal`, cột `NUMERIC(15,2)` |
| Đổi giá làm sai lịch sử | BR05, BR08 | Mỗi dòng công lưu snapshot giá, loại, khu vực, đơn vị, biển số; giá đã dùng không sửa được (409 `PRICE_IN_USE`), chỉ tạo phiên bản mới từ ngày X (tự đóng giá cũ) và chặn đổi giá hồi tố nếu đã có công dùng |
| Khoảng giá chồng lấn | BR05 | Kiểm tra trong service (khóa dòng loại công) **và** exclusion constraint `daterange` trên PostgreSQL (btree_gist) |
| Ngày công sai do giờ máy | BR03 | Ngày nghiệp vụ = giờ Asia/Ho_Chi_Minh của server; timestamp lưu UTC (`timestamptz`) |
| Retry tạo công trùng | BR13, T04, T11 | Bảng `idempotency_keys` (unique user+key, hash payload): cùng key trả lại kết quả cũ, khác payload → 409; unique `(driver_id, work_date)` |
| Sửa đồng thời | BR13 | Cột `version` trên công và kỳ, client gửi `version` khi submit/duyệt/chốt → 409 `VERSION_CONFLICT` |
| Ghi lọt vào kỳ đã chốt | BR11, T10 | Mọi ghi công khóa dòng kỳ `FOR SHARE`; tổng hợp/chốt khóa `FOR UPDATE`; thứ tự khóa thống nhất *kỳ → công* tránh deadlock. Test T10 chạy đồng thời thật trên PostgreSQL |
| Tính lại cộng dồn | BR10, T07 | Mỗi lần tổng hợp tạo `calc_run` mới, bản cũ `is_current=false`; chi tiết lương tham chiếu `source_detail_id` (unique trong một bảng lương) |
| Công thay đổi sau khi xác nhận kỳ | Mục 04 | Duyệt/thu hồi công → kỳ `needs_recalc`, APPROVED quay về REVIEWING; xác nhận/chốt bị chặn tới khi tổng hợp lại |
| Chốt khi còn hồ sơ tồn | M06-04 | Chặn nếu còn công Nháp/Chờ duyệt/Trả lại hoặc điều chỉnh chờ duyệt; đối chiếu lại tổng nguồn với bảng lương trước khi khóa |
| Lộ dữ liệu người khác | M01-03, T14 | RBAC theo quyền + phạm vi dữ liệu (Tài xế: bản thân; Quản lý: các đội được gán; Kế toán/Chốt/Admin: tất cả). Ngoài phạm vi trả 404 |
| Tách quyền | Mục 02 | Quản lý không sửa giá; Admin không chốt/sửa lương; người tạo điều chỉnh không tự duyệt; Quản lý không tự duyệt công của mình |

## 3. Giả định thiết kế cho các câu hỏi Q01–Q12 (chờ khách hàng xác nhận)

| ID | Giả định đang dùng | Chỗ cần đổi nếu khác |
| --- | --- | --- |
| Q01 | Số lượng là số nguyên dương theo đơn vị của loại công (mặc định `container`); không hệ số | `WorkType.unit`, `attendance_service._validate_qty` |
| Q02 | 1 phiên / tài xế / ngày, 1 xe thực tế / phiên | unique `attendances(driver_id, work_date)` |
| Q03 | Nhập tổng hợp theo dòng (loại × khu vực), chưa có mã container/chuyến | M12-03 |
| Q04 | Dữ liệu mẫu theo SRS mục 10 (Cát Lái, Bình Dương, Đồng Nai; 20ft/40ft) | `flask seed-demo` |
| Q05 | Quản lý duyệt **cả ngày công**, theo đội | `approval_service` |
| Q06 | Không có hạn gửi; công phát sinh sau chốt xử lý bằng điều chỉnh | `payroll_adjustments` |
| Q07 | Chỉ tiền công theo sản lượng; không lương cơ bản/thuế/BH | M12-04 |
| Q08 | Không GPS/ảnh; online + retry an toàn, không offline đầy đủ | M12-01/02 |
| Q09 | Chưa có số liệu tải; Gunicorn workers cấu hình qua env | `gunicorn.conf.py` |
| Q10 | Tài khoản phát hành Apple/Google do khách hàng sở hữu | M11-04 |
| Q11 | Mẫu Excel: TongHop + ChiTiet; tiền làm tròn đến đồng (VND) | `report_service.export_period_xlsx` |
| Q12 | Xe thay thế phải có trong danh mục xe, không cần duyệt riêng; hiển thị trong bất thường | `attendance_service.check_in` |

## 4. Điều chỉnh so với SRS

- **Web Admin dùng Flask + Jinja** thay cho React, theo yêu cầu "Python + Flask", và để dùng chung service layer.
  Quyền vẫn kiểm tra ở server cho mọi thao tác. Nếu sau này cần SPA, REST API đã đủ để xây React.
- **Kỳ lương tự tạo** khi tài xế check-in ngày đầu tiên của tháng (ngoài việc Kế toán tạo tay), để không chặn chấm công.
- **Thu hồi duyệt** đưa công về trạng thái *Trả lại* để tài xế sửa (SRS chỉ nêu "thu hồi kèm lý do").
- **Dòng thiếu giá vẫn được lưu** (để không mất dữ liệu nhập), đánh dấu `price_missing`, không tính 0 và **không cho gửi duyệt** (T02).

## 5. Đối chiếu Backlog → mã nguồn

| ID | Trạng thái | Vị trí |
| --- | --- | --- |
| M01-01..04 | Xong | `tms/__init__.py`, `services/auth_service.py`, `user_service.py`, `common/rbac.py`, `migrations/` |
| M02-01..04 | Xong | `services/fleet_service.py`, `api/v1/fleet.py` |
| M03-01..04 | Xong | `services/catalog_service.py`, exclusion constraint trong migration `0001` |
| M04-01..05 | Xong | `services/attendance_service.py`, `api/v1/attendance.py` |
| M05-01..04 | Xong | `services/approval_service.py` |
| M06-01..05 | Xong | `services/payroll_service.py`, `period_service.py` |
| M07-01..05 | Xong (Jinja) | `tms/admin/` |
| M08-01..07 | Đã viết mã, **chưa build** trong môi trường phát triển này | `mobile/` |
| M09-01..03 | Xong | `services/report_service.py` |
| M10-01 | Xong | `common/audit.py`, `common/observability.py` |
| M10-02 | Đã viết, cần chạy trên máy có Docker | `backend/Dockerfile`, `deploy/`, `.github/workflows/ci.yml` |
| M10-03 | Script xong; quy trình dump → mã hóa → restore → đối chiếu đã chạy thử trên PostgreSQL | `deploy/scripts/backup.sh`, `restore_verify.sh` |
| M10-04 | Mức cơ bản (health, đĩa, backup, tỉ lệ 5xx → webhook) | `deploy/scripts/healthcheck.sh` |
| M11-01 | Xong – 45 test trên PostgreSQL, gồm T01–T10, T12, T14 | `backend/tests/` |
| M11-02 | Web E2E qua test client; E2E mobile cần thiết bị/emulator | `tests/test_admin_web.py` |
| M11-03..04 | Việc với khách hàng (UAT, phát hành store, đào tạo) | – |
| M12 | Ngoài MVP – chưa làm | – |

## 6. Việc tiếp theo đề xuất

1. Khách hàng trả lời Q01–Q12; cập nhật giả định ở mục 3.
2. Chạy `flutter create` + build Android/iOS, thử trên thiết bị thật (T11: tắt mạng khi gửi).
3. Dựng staging bằng `deploy/docker-compose.yml`, cấu hình TLS, cron backup/healthcheck, diễn tập restore.
4. Đo tải staging (mục tiêu p95 < 500 ms, 100 người dùng đồng thời) khi có số liệu Q09.
5. Bổ sung OpenAPI tự sinh (ví dụ `flask-smorest`/`spectree`) từ các schema pydantic sẵn có.

## v0.2 – Điều độ, ca tài xế, tiền & lương theo chuyến (M13–M20)

Tham chiếu nghiệp vụ hệ thống mẫu (tms.unilogistics.vn) + đặc tả `DAPMS v0.2` (Claude Doc). Các điểm chưa chốt
(Q13–Q30) không mã hóa cứng mà đưa thành **cấu hình** (`/admin/settings`, bảng `settings`):

| Nhóm | Cấu hình chính | Mặc định |
| --- | --- | --- |
| Tiền chuyến | `pay.scope` TRIP / LEG, `pay.require_rate`, `pay.split_by_legs`, `pay.surcharge_enabled`, `revenue.enabled` | TRIP, bắt buộc giá |
| Điều độ | `dispatch.require_open_shift`, `dispatch.accept_timeout_min`, `dispatch.idle_alert_hours`, `dispatch.cutoff_alert_hours`, `trip.photo_required_legs`, `trip.late_sync_minutes` | |
| Ca | `shift.require_zone`, `shift.max_hours`, `shift.forgot_checkout_hours`, `shift.ping_minutes`, `shift.location_retention_days` | |
| Lương | `payroll.default_mode` QTY / TRIP, `payroll.cap_base_at_standard`, `payroll.count_paid_leave`, `payroll.rounding`, `payroll.insurance_*`, `payroll.pit_*`, `payroll.salary_advance_deduct` | QTY (giữ cách v0.1) |
| Tạm ứng / chi phí | `advance.limit_lead`, `advance.limit_manager`, `advance.max_outstanding`, `advance.settle_days`, `expense.require_photo` | 2 tr / 10 tr |

Luồng chính: Đơn (Booking/Bill) → Container → Chuyến (chặng theo mẫu XUẤT: lấy rỗng → đóng hàng → hạ cảng; NHẬP:
lấy hàng → giao kho → trả rỗng; NỘI ĐỊA) → giao tài xế đang trong ca → tài xế nhận lệnh, báo mốc từng chặng (GPS, ảnh
EIR, số cont/seal, hỗ trợ offline) → hoàn thành → trưởng ca duyệt (bảng giá theo khách > tuyến > vùng > km > đồng giá,
phụ phí chờ/đêm/nặng) → kỳ lương chế độ TRIP gộp: lương cơ bản theo ca, tiền chuyến, phụ phí, phụ cấp, thưởng/phạt,
BHXH, thuế TNCN (tùy chọn), trừ ứng lương, bù trừ công nợ tạm ứng → chốt kỳ khóa chuyến.

Vai trò mới: Điều độ viên, Trưởng ca điều độ, Thủ quỹ (phạm vi theo đội như Quản lý; Thủ quỹ toàn công ty).
Kiểm thử: `tests/test_v2_flow.py` (luồng đầy đủ + ngoại lệ), `tests/test_admin_v2.py` (mọi trang web theo 7 vai trò).
Giới hạn còn lại: app chỉ gửi vị trí khi đang mở (chưa theo dõi nền); đẩy thông báo FCM cần `FCM_SERVER_KEY`.
