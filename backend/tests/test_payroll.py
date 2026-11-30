"""M06: trạng thái kỳ, chặn chốt khi tồn đọng, đối chiếu, điều chỉnh sau chốt, thu hồi duyệt."""

import io
from datetime import date

from openpyxl import Workbook

from .conftest import CATLAI, CONT20


def _day(api, on_day, d, user="taixe1", qty=1, approve=True):
    on_day(d)
    att = api.checkin(user).get_json()
    api.add(att["id"], CONT20, CATLAI, qty, user=user)
    api.submit(att["id"], user=user)
    if approve:
        api.approve(att["id"])
    return att


def test_close_blocked_by_pending(api, on_day):
    a = _day(api, on_day, date(2026, 11, 3))
    _day(api, on_day, date(2026, 11, 3), user="taixe2", approve=False)
    pid = a["period_id"]
    api.post("ketoan", f"/api/v1/payroll-periods/{pid}/calculate")
    api.post("chotky", f"/api/v1/payroll-periods/{pid}/approve", json={"version": api.period_version(pid)})
    r = api.post("chotky", f"/api/v1/payroll-periods/{pid}/close", json={"version": api.period_version(pid)})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "PENDING_RECORDS"
    assert r.get_json()["error"]["pending"]["attendances"] == {"SUBMITTED": 1}


def test_approval_after_confirm_returns_to_reviewing(api, on_day):
    a = _day(api, on_day, date(2026, 11, 3))
    pid = a["period_id"]
    api.post("ketoan", f"/api/v1/payroll-periods/{pid}/calculate")
    api.post("chotky", f"/api/v1/payroll-periods/{pid}/approve", json={"version": api.period_version(pid)})
    b = _day(api, on_day, date(2026, 11, 4), user="taixe2")
    p = api.get("ketoan", f"/api/v1/payroll-periods/{pid}").get_json()
    assert p["status"] == "REVIEWING" and p["needs_recalc"] is True
    r = api.post("chotky", f"/api/v1/payroll-periods/{pid}/approve", json={"version": p["version"]})
    assert r.get_json()["error"]["code"] == "NEEDS_RECALC"
    assert b["period_id"] == pid
    assert api.calc_approve_close(pid).status_code == 200
    att = api.get("taixe1", f"/api/v1/attendances/{a['id']}").get_json()
    assert att["status"] == "LOCKED"
    payroll = api.get("taixe1", "/api/v1/payrolls/me").get_json()["items"][0]
    assert payroll["is_final"] is True


def test_stale_version_rejected(api, on_day):
    a = _day(api, on_day, date(2026, 11, 3))
    pid = a["period_id"]
    api.post("ketoan", f"/api/v1/payroll-periods/{pid}/calculate")
    r = api.post("chotky", f"/api/v1/payroll-periods/{pid}/approve", json={"version": 1})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "VERSION_CONFLICT"


def test_revoke_approval(api, on_day):
    a = _day(api, on_day, date(2026, 11, 3), qty=2)
    pid = a["period_id"]
    api.post("ketoan", f"/api/v1/payroll-periods/{pid}/calculate")
    assert api.post("quanly", f"/api/v1/attendances/{a['id']}/revoke", json={"reason": "x"}).status_code == 403
    r = api.post("ketoan", f"/api/v1/attendances/{a['id']}/revoke", json={"reason": "Nhập nhầm"})
    assert r.status_code == 200 and r.get_json()["status"] == "RETURNED"
    assert api.get("ketoan", f"/api/v1/payroll-periods/{pid}").get_json()["needs_recalc"] is True
    res = api.post("ketoan", f"/api/v1/payroll-periods/{pid}/calculate").get_json()
    assert res["total_amount"] == "0"


def test_adjustment_after_close(api, on_day):
    a = _day(api, on_day, date(2026, 11, 3))
    nov = a["period_id"]
    assert api.calc_approve_close(nov).status_code == 200
    dec = api.post("ketoan", "/api/v1/payroll-periods", json={"year": 2026, "month": 12}).get_json()["id"]
    assert api.post("ketoan", "/api/v1/payroll-periods", json={"year": 2026, "month": 12}).status_code == 409
    # Không điều chỉnh vào kỳ đã chốt
    r = api.post("ketoan", "/api/v1/payroll-adjustments", json={
        "driver_id": 1, "source_period_id": nov, "target_period_id": nov, "amount": 50000, "reason": "Bù"})
    assert r.status_code == 409
    r = api.post("ketoan", "/api/v1/payroll-adjustments", json={
        "driver_id": 1, "source_period_id": nov, "target_period_id": dec, "amount": -50000, "reason": "Trừ nhầm"})
    assert r.status_code == 201
    adj = r.get_json()
    assert api.post("ketoan", f"/api/v1/payroll-adjustments/{adj['id']}/approve").status_code == 403
    assert api.post("chotky", f"/api/v1/payroll-adjustments/{adj['id']}/approve").status_code == 200
    res = api.post("ketoan", f"/api/v1/payroll-periods/{dec}/calculate").get_json()
    assert res["total_amount"] == "-50000"
    # Kỳ gốc vẫn giữ nguyên
    nov_total = api.get("ketoan", f"/api/v1/payroll-periods/{nov}").get_json()["summary"]["total_amount"]
    assert nov_total == "150000"


def test_anomalies(api, on_day):
    on_day(date(2026, 11, 5))
    att = api.checkin(vehicle_id=3, reason="Xe hỏng").get_json()
    api.add(att["id"], CONT20, CATLAI, 1)
    api.add(att["id"], CONT20, CATLAI, 25)
    res = api.get("quanly", f"/api/v1/payroll-periods/{att['period_id']}/anomalies").get_json()
    c = res["counts"]
    assert c["suspected_duplicates"] == 1 and c["not_approved"] == 1 and c["vehicle_changes"] == 1
    assert c["large_quantity"] == 1


def test_driver_summary(api, on_day):
    _day(api, on_day, date(2026, 11, 3), qty=2)
    _day(api, on_day, date(2026, 11, 4), qty=1, approve=False)
    s = api.get("taixe1", "/api/v1/payrolls/me/summary?month=2026-11").get_json()
    assert s["approved_amount"] == "300000" and s["provisional_amount"] == "450000"
    assert s["working_days"] == 2 and s["pending_count"] == 1 and s["final"] is False


def test_report(api, on_day):
    _day(api, on_day, date(2026, 11, 3), qty=2)
    _day(api, on_day, date(2026, 11, 4), qty=1, user="taixe2")
    r = api.get("ketoan", "/api/v1/reports/attendance?date_from=2026-11-01&date_to=2026-11-30&group_by=driver")
    rows = r.get_json()["rows"]
    assert {x["driver_code"]: x["amount"] for x in rows} == {"TX001": "300000.00", "TX002": "150000.00"}
    r = api.get("ketoan", "/api/v1/reports/attendance?date_from=2026-11-01&date_to=2026-11-30&group_by=month")
    assert r.get_json()["rows"][0]["month"] == "2026-11"
    assert api.get("taixe1", "/api/v1/reports/attendance?date_from=2026-11-01&date_to=2026-11-30").status_code == 403


def test_import_preview_and_commit(api):
    wb = Workbook()
    ws = wb.active
    ws.append(["code", "name"])
    ws.append(["CATLAI", "Trùng DB"])
    ws.append(["TANCANG", "Tân Cảng"])
    ws.append(["TANCANG", "Trùng file"])
    ws.append([None, "Thiếu mã"])
    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    r = api.client.post("/api/v1/imports/areas", headers=api.h("admin"),
                        data={"file": (io.BytesIO(data), "areas.xlsx")}, content_type="multipart/form-data")
    res = r.get_json()
    assert res["total"] == 4 and res["errors"] == 3 and res["committed"] is False
    r = api.client.post("/api/v1/imports/areas?commit=1", headers=api.h("admin"),
                        data={"file": (io.BytesIO(data), "areas.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 422
    ok = Workbook()
    ok.active.append(["code", "name"])
    ok.active.append(["TANCANG", "Tân Cảng"])
    buf = io.BytesIO()
    ok.save(buf)
    r = api.client.post("/api/v1/imports/areas?commit=1", headers=api.h("admin"),
                        data={"file": (io.BytesIO(buf.getvalue()), "a.xlsx")}, content_type="multipart/form-data")
    assert r.get_json()["committed"] is True


def test_assignment_overlap(api):
    r = api.post("admin", "/api/v1/assignments", json={
        "driver_id": 1, "vehicle_id": 3, "valid_from": "2026-01-01", "valid_to": "2026-03-01"})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "ASSIGNMENT_OVERLAP"
    # Đổi xe mặc định từ ngày mới: tự đóng phân bổ cũ
    r = api.post("admin", "/api/v1/assignments", json={"driver_id": 1, "vehicle_id": 3, "valid_from": "2026-12-15"})
    assert r.status_code == 201


def test_plate_normalization(api):
    r = api.post("admin", "/api/v1/vehicles", json={"license_plate": "51c 12345"})
    assert r.status_code == 409  # trùng 51C-123.45 sau chuẩn hóa
