"""Kịch bản UAT T01–T14 (SRS mục 13). T11 kiểm thử ở mobile, T13 bằng script restore."""

import io
import threading
import time
import uuid
from datetime import date

from openpyxl import load_workbook
from sqlalchemy import select, text

from tms.extensions import db
from tms.models import Attendance

from .conftest import BINHDUONG, CATLAI, CONT20, CONT40, DONGNAI, SPARE_VEHICLE

TODAY = date(2026, 11, 25)


def _approved_day(api, on_day, d=TODAY, user="taixe1", lines=((CONT20, CATLAI, 3),)):
    on_day(d)
    att = api.checkin(user).get_json()
    for wt, ar, q in lines:
        assert api.add(att["id"], wt, ar, q, user=user).status_code == 201
    assert api.submit(att["id"], user=user).status_code == 200
    assert api.approve(att["id"]).status_code == 200
    return att


# T01
def test_t01_change_vehicle_without_reason(api, on_day, app):
    on_day(TODAY)
    r = api.checkin(vehicle_id=SPARE_VEHICLE)
    assert r.status_code == 422
    assert "reason" in r.get_json()["error"]["field_errors"]
    with app.app_context():
        assert db.session.scalar(select(Attendance)) is None
    r = api.checkin(vehicle_id=SPARE_VEHICLE, reason="Xe mặc định hỏng")
    assert r.status_code == 201
    body = r.get_json()
    assert body["vehicle_changed"] and body["default_plate"] == "51C-123.45" and body["actual_plate"] == "51D-111.22"
    # Xe mặc định không đổi
    me = api.get("taixe1", "/api/v1/drivers/me").get_json()["driver"]
    assert me["default_vehicle"]["license_plate"] == "51C-123.45"


# T02
def test_t02_overlap_and_missing_price(api, on_day, app):
    r = api.post("ketoan", "/api/v1/pricing-rules", json={
        "work_type_id": CONT20, "area_id": CATLAI, "price": 999, "valid_from": "2026-01-15", "valid_to": "2026-02-01"})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "PRICE_OVERLAP"

    with app.app_context():
        from tms.services import catalog_service
        wt = catalog_service.create_work_type("HOTRO", "Công hỗ trợ", "lượt")
        wt_id = wt.id
    on_day(TODAY)
    att = api.checkin().get_json()
    r = api.add(att["id"], wt_id, CATLAI, 2)
    assert r.status_code == 201
    line = r.get_json()
    assert line["price_missing"] is True and line["amount"] is None  # không tính 0 mặc định
    r = api.submit(att["id"])
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "PRICE_NOT_FOUND"


# T03
def test_t03_amount_calculation(api, on_day):
    on_day(TODAY)
    att = api.checkin().get_json()
    r = api.add(att["id"], CONT20, CATLAI, 3)
    assert r.get_json()["unit_price"] == "150000" and r.get_json()["amount"] == "450000"
    api.add(att["id"], CONT40, BINHDUONG, 2)
    api.add(att["id"], CONT40, DONGNAI, 1)
    full = api.get("taixe1", f"/api/v1/attendances/{att['id']}").get_json()
    assert full["total_quantity"] == 6 and full["total_amount"] == "1250000"  # SRS mục 10


def test_t03_client_cannot_send_amount(api, on_day):
    on_day(TODAY)
    att = api.checkin().get_json()
    r = api.post("taixe1", f"/api/v1/attendances/{att['id']}/details",
                 json={"work_type_id": CONT20, "area_id": CATLAI, "quantity": 3, "amount": 1})
    assert r.status_code == 422
    for bad in (0, -1, 1.5, "3"):
        r = api.post("taixe1", f"/api/v1/attendances/{att['id']}/details",
                     json={"work_type_id": CONT20, "area_id": CATLAI, "quantity": bad})
        assert r.status_code == 422, bad


# T04
def test_t04_idempotent_retry(api, on_day, app):
    on_day(TODAY)
    key = str(uuid.uuid4())
    r1 = api.post("taixe1", "/api/v1/attendances/check-in", json={}, idem=key)
    r2 = api.post("taixe1", "/api/v1/attendances/check-in", json={}, idem=key)
    assert r1.status_code == r2.status_code == 201
    assert r1.get_json()["id"] == r2.get_json()["id"]
    assert r2.headers.get("Idempotent-Replayed") == "true"
    r3 = api.post("taixe1", "/api/v1/attendances/check-in", json={"note": "khác"}, idem=key)
    assert r3.status_code == 409 and r3.get_json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    with app.app_context():
        assert len(db.session.scalars(select(Attendance)).all()) == 1
    # Thiếu key -> từ chối
    r4 = api.client.post("/api/v1/attendances/check-in", json={}, headers=api.h("taixe1"))
    assert r4.status_code == 422


def test_t04_detail_retry_does_not_duplicate(api, on_day):
    on_day(TODAY)
    att = api.checkin().get_json()
    key = str(uuid.uuid4())
    body = {"work_type_id": CONT20, "area_id": CATLAI, "quantity": 3}
    a = api.post("taixe1", f"/api/v1/attendances/{att['id']}/details", json=body, idem=key)
    b = api.post("taixe1", f"/api/v1/attendances/{att['id']}/details", json=body, idem=key)
    assert a.get_json()["id"] == b.get_json()["id"]
    full = api.get("taixe1", f"/api/v1/attendances/{att['id']}").get_json()
    assert len(full["details"]) == 1


# T05
def test_t05_driver_cannot_approve(api, on_day):
    on_day(TODAY)
    att = api.checkin().get_json()
    api.add(att["id"], CONT20, CATLAI, 1)
    api.submit(att["id"])
    assert api.post("taixe1", f"/api/v1/attendances/{att['id']}/approve").status_code == 403
    assert api.post("taixe2", f"/api/v1/attendances/{att['id']}/approve").status_code == 403


# T06
def test_t06_return_and_resubmit(api, on_day):
    on_day(TODAY)
    att = api.checkin().get_json()
    d = api.add(att["id"], CONT20, CATLAI, 3).get_json()
    api.submit(att["id"])
    # Đã gửi thì không sửa được
    assert api.patch("taixe1", f"/api/v1/details/{d['id']}", json={"quantity": 2}).status_code == 409
    r = api.post("quanly", f"/api/v1/attendances/{att['id']}/reject", json={"reason": ""})
    assert r.status_code == 422
    r = api.post("quanly", f"/api/v1/attendances/{att['id']}/reject", json={"reason": "Sai số lượng"})
    assert r.status_code == 200 and r.get_json()["status"] == "RETURNED"
    r = api.patch("taixe1", f"/api/v1/details/{d['id']}", json={"quantity": 2})
    assert r.status_code == 200 and r.get_json()["amount"] == "300000"
    assert api.submit(att["id"]).status_code == 200
    assert api.approve(att["id"]).status_code == 200
    hist = api.get("quanly", f"/api/v1/attendances/{att['id']}").get_json()["history"]
    assert [h["action"] for h in hist] == ["SUBMIT", "RETURN", "SUBMIT", "APPROVE"]
    assert hist[1]["reason"] == "Sai số lượng" and hist[1]["actor"] == "Quản lý đội 1"
    # Bản đã duyệt không sửa trực tiếp
    assert api.patch("taixe1", f"/api/v1/details/{d['id']}", json={"quantity": 5}).status_code == 409


def test_version_conflict_on_submit(api, on_day):
    on_day(TODAY)
    att = api.checkin().get_json()
    api.add(att["id"], CONT20, CATLAI, 1)
    r = api.post("taixe1", f"/api/v1/attendances/{att['id']}/submit", json={"version": 1})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "VERSION_CONFLICT"


# T07
def test_t07_recalculate_twice_no_double(api, on_day):
    att = _approved_day(api, on_day)
    pid = att["period_id"]
    r1 = api.post("ketoan", f"/api/v1/payroll-periods/{pid}/calculate").get_json()
    r2 = api.post("ketoan", f"/api/v1/payroll-periods/{pid}/calculate").get_json()
    assert r1["total_amount"] == r2["total_amount"] == "450000"
    payrolls = api.get("ketoan", f"/api/v1/payrolls?period_id={pid}").get_json()
    assert payrolls["total"] == 1 and payrolls["items"][0]["calc_run"] == 2
    allruns = api.get("ketoan", f"/api/v1/payrolls?period_id={pid}&all_runs=1").get_json()
    assert allruns["total"] == 2


# T08
def test_t08_month_boundary(api, on_day):
    a = _approved_day(api, on_day, d=date(2026, 11, 30))
    b = _approved_day(api, on_day, d=date(2026, 12, 1), lines=((CONT40, CATLAI, 1),))
    assert a["period_id"] != b["period_id"]
    nov = api.get("taixe1", "/api/v1/attendances/history?month=2026-11").get_json()
    dec = api.get("taixe1", "/api/v1/attendances/history?month=2026-12").get_json()
    assert [x["work_date"] for x in nov["items"]] == ["2026-11-30"]
    assert [x["work_date"] for x in dec["items"]] == ["2026-12-01"]
    t1 = api.post("ketoan", f"/api/v1/payroll-periods/{a['period_id']}/calculate").get_json()
    t2 = api.post("ketoan", f"/api/v1/payroll-periods/{b['period_id']}/calculate").get_json()
    assert (t1["total_amount"], t2["total_amount"]) == ("450000", "200000")


# T09
def test_t09_price_change_after_close(api, on_day):
    att = _approved_day(api, on_day, d=date(2026, 11, 15))
    pid = att["period_id"]
    assert api.calc_approve_close(pid).status_code == 200
    before = api.get("ketoan", f"/api/v1/payrolls?period_id={pid}").get_json()["items"][0]
    # Giá đang dùng không được sửa trực tiếp
    rule_id = api.get("ketoan", f"/api/v1/pricing-rules?work_type_id={CONT20}&area_id={CATLAI}").get_json()["items"][0]["id"]
    assert api.patch("ketoan", f"/api/v1/pricing-rules/{rule_id}", json={"price": 170000}).status_code == 409
    # Tạo phiên bản giá mới từ 16/11 (không hồi tố)
    r = api.post("ketoan", "/api/v1/pricing-rules", json={
        "work_type_id": CONT20, "area_id": CATLAI, "price": 170000, "valid_from": "2026-11-16"})
    assert r.status_code == 201
    after = api.get("ketoan", f"/api/v1/payrolls?period_id={pid}").get_json()["items"][0]
    assert before["total_amount"] == after["total_amount"] == "450000"
    # Không được tính lại / ghi công vào kỳ đã chốt
    assert api.post("ketoan", f"/api/v1/payroll-periods/{pid}/calculate").status_code == 409
    # Ngày 16/11 dùng giá mới, 15/11 giữ giá cũ (SRS mục 10)
    q = f"/api/v1/pricing-rules/lookup?work_type_id={CONT20}&area_id={CATLAI}&date="
    assert api.get("taixe1", q + "2026-11-15").get_json()["price"] == "150000"
    assert api.get("taixe1", q + "2026-11-16").get_json()["price"] == "170000"


def test_backdated_price_rejected_when_used(api, on_day):
    on_day(date(2026, 11, 20))
    att = api.checkin().get_json()
    api.add(att["id"], CONT20, CATLAI, 1)
    r = api.post("ketoan", "/api/v1/pricing-rules", json={
        "work_type_id": CONT20, "area_id": CATLAI, "price": 1, "valid_from": "2026-11-10"})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "PRICE_IN_USE"


# T10
def test_t10_write_into_closed_period_rejected(api, on_day):
    att = _approved_day(api, on_day, d=date(2026, 11, 10))
    assert api.calc_approve_close(att["period_id"]).status_code == 200
    on_day(date(2026, 11, 28))
    r = api.checkin(user="taixe2")
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "PERIOD_CLOSED"
    r = api.post("taixe1", f"/api/v1/attendances/{att['id']}/details",
                 json={"work_type_id": CONT20, "area_id": CATLAI, "quantity": 1})
    assert r.status_code == 409


def test_t10_concurrent_close_blocks_write(api, on_day, app):
    """Một phiên giữ khóa FOR UPDATE trên kỳ (đang chốt); ghi công đồng thời phải chờ và bị từ chối."""
    on_day(date(2026, 11, 26))
    att = api.checkin().get_json()
    pid = att["period_id"]
    headers = api.h("taixe1")
    result = {}

    engine = None
    with app.app_context():
        engine = db.engine
    conn = engine.connect()
    tx = conn.begin()
    conn.execute(text("SELECT id FROM payroll_periods WHERE id = :id FOR UPDATE"), {"id": pid})

    def writer():
        c = app.test_client()
        r = c.post(f"/api/v1/attendances/{att['id']}/details", headers=headers,
                   json={"work_type_id": CONT20, "area_id": CATLAI, "quantity": 1})
        result["status"] = r.status_code
        result["code"] = (r.get_json() or {}).get("error", {}).get("code")

    t = threading.Thread(target=writer)
    t.start()
    time.sleep(0.8)
    assert t.is_alive(), "Ghi công phải chờ khóa kỳ"
    conn.execute(text("UPDATE payroll_periods SET status='CLOSED' WHERE id = :id"), {"id": pid})
    tx.commit()
    conn.close()
    t.join(10)
    assert result == {"status": 409, "code": "PERIOD_CLOSED"}


# T12
def test_t12_export_matches_db(api, on_day, app):
    a = _approved_day(api, on_day, d=date(2026, 11, 3),
                      lines=((CONT20, CATLAI, 3), (CONT40, BINHDUONG, 2), (CONT40, DONGNAI, 1)))
    _approved_day(api, on_day, d=date(2026, 11, 3), user="taixe2", lines=((CONT20, BINHDUONG, 4),))
    pid = a["period_id"]
    assert api.calc_approve_close(pid).status_code == 200
    r = api.get("ketoan", f"/api/v1/payroll-periods/{pid}/export")
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.data))
    ws = wb["TongHop"]
    rows = [row for row in ws.iter_rows(min_row=6, values_only=True)]
    total_row = rows[-1]
    assert total_row[1] == "TỔNG" and total_row[7] == 1250000 + 800000
    detail_total = list(wb["ChiTiet"].iter_rows(values_only=True))[-1]
    assert detail_total[11] == 2050000 and detail_total[9] == 10
    with app.app_context():
        db_total = db.session.execute(text(
            "SELECT SUM(total_amount) FROM payrolls WHERE period_id=:p AND is_current"), {"p": pid}).scalar()
    assert int(db_total) == 2050000


# T14
def test_t14_cannot_read_others(api, on_day):
    att = _approved_day(api, on_day, user="taixe2", lines=((CONT20, CATLAI, 1),))
    pid = att["period_id"]
    api.post("ketoan", f"/api/v1/payroll-periods/{pid}/calculate")
    payroll_id = api.get("ketoan", f"/api/v1/payrolls?period_id={pid}").get_json()["items"][0]["id"]
    assert api.get("taixe1", f"/api/v1/payrolls/{payroll_id}").status_code in (403, 404)
    assert api.get("taixe1", f"/api/v1/attendances/{att['id']}").status_code == 404
    assert api.get("taixe1", "/api/v1/payrolls").status_code == 403
    mine = api.get("taixe1", "/api/v1/payrolls/me").get_json()
    assert mine["total"] == 0
    hist = api.get("taixe1", "/api/v1/attendances/history").get_json()
    assert hist["total"] == 0
    assert api.get("taixe2", f"/api/v1/payrolls/{payroll_id}").status_code == 200


def test_manager_scope(api, on_day, app):
    with app.app_context():
        from tms.services import fleet_service, user_service
        t2 = user_service.create_team("DOI2", "Đội 2")
        fleet_service.update_driver(2, team_id=t2.id)
    on_day(TODAY)
    att = api.checkin(user="taixe2").get_json()
    api.add(att["id"], CONT20, CATLAI, 1, user="taixe2")
    api.submit(att["id"], user="taixe2")
    q = api.get("quanly", "/api/v1/approvals/queue").get_json()
    assert q["total"] == 0  # quản lý đội 1 không thấy tài xế đội 2
    assert api.approve(att["id"]).status_code == 404
