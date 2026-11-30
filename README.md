# DAPMS – Hệ thống chấm công & tiền công tài xế container (TMS-HTP)

Một backend **Python/Flask + PostgreSQL** phục vụ **Web Admin** (Flask/Jinja) và **app tài xế Flutter** (Android/iOS).

| Thành phần | Thư mục | Công nghệ |
| --- | --- | --- |
| REST API `/api/v1` + Web Admin `/admin` | `backend/` | Flask 3, SQLAlchemy 2, Alembic, Pydantic, Argon2, PyJWT, openpyxl |
| App tài xế | `mobile/` | Flutter 3, http, flutter_secure_storage |
| Triển khai | `deploy/` | Docker Compose, Nginx TLS, Gunicorn, script backup/restore/giám sát |
| Tài liệu | `docs/` | Phân tích SRS, API, runbook |

Tài liệu: [Phân tích & giả định](docs/ANALYSIS.md) · [API](docs/API.md) · [Triển khai](docs/DEPLOYMENT.md) · [Mobile](mobile/README.md)

## Kiến trúc

```
Flutter app ─┐
             ├─ HTTPS/Nginx ─ Gunicorn/Flask ─┬─ api/v1 (Blueprint, Pydantic) ─┐
Web Admin ───┘                                └─ admin (Jinja, CSRF) ──────────┴─ services ─ SQLAlchemy ─ PostgreSQL
```

`services/` chứa toàn bộ nghiệp vụ và transaction (Attendance, Pricing/Catalog, Approval, Payroll, Report); API và Web
chỉ là lớp vào/ra mỏng, nên quy tắc nghiệp vụ chỉ được viết một lần.

## Chạy môi trường dev

Yêu cầu: Python 3.11+ và PostgreSQL 14+ (cần extension `btree_gist`, có sẵn trong bản PostgreSQL chuẩn).

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
createdb tms && createdb tms_test
export DATABASE_URL=postgresql+psycopg2://postgres@localhost/tms FLASK_APP=wsgi.py
flask db upgrade
flask seed-demo          # dữ liệu mẫu SRS mục 10
flask run --port 8000    # http://localhost:8000/admin
```

Tài khoản demo (mật khẩu `Demo@123`):

| Tài khoản | Vai trò | Dùng ở |
| --- | --- | --- |
| `admin` | Quản trị: tài khoản, danh mục, xe, audit | Web |
| `ketoan` | Kế toán: bảng giá, tổng hợp kỳ, điều chỉnh, xuất Excel | Web |
| `chotky` | Người chốt kỳ: xác nhận, chốt, duyệt điều chỉnh | Web |
| `quanly` | Quản lý đội 1: duyệt / trả lại công | Web |
| `taixe1`, `taixe2` | Tài xế | App mobile |

## Kiểm thử

```bash
cd backend
export TEST_DATABASE_URL=postgresql+psycopg2://postgres@localhost/tms_test
pytest -q          # 45 test: auth/RBAC, UAT T01–T10, T12, T14, kỳ lương, Web Admin
ruff check tms tests
```

Kiểm thử chạy trên PostgreSQL thật (không dùng SQLite) để kiểm tra được exclusion constraint, row lock và
kịch bản chốt kỳ đồng thời (T10).

## Trạng thái so với Backlog

MVP M01–M07 và M09 đã có code và test; M08 (mobile) đã viết mã, cần build trên máy có Flutter SDK; M10 có Docker,
Nginx, CI và script vận hành; M12 ngoài MVP. Chi tiết và các giả định Q01–Q12: [docs/ANALYSIS.md](docs/ANALYSIS.md).
