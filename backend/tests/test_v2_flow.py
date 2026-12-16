"""v0.2: đơn hàng → chuyến → ca → mốc → duyệt → tạm ứng → chi phí → giải trừ → lương theo chuyến."""

import uuid
from decimal import Decimal

import pytest

from tms.services.dispatch_service import valid_container_no

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
# id theo seed_v2
LOC_CATLAI, LOC_ICD, LOC_KHO, LOC_BAIXE = 1, 2, 3, 4
CUST, MSK = 1, 1
CAT_NANG = 1
BAIXE = {"lat": 10.8001, "lng": 106.7501}


def cont_no(prefix="MSKU", serial="123456"):
    for cd in range(10):
        if valid_container_no(f"{prefix}{serial}{cd}"):
            return f"{prefix}{serial}{cd}"
    raise AssertionError


def upload(api, user="taixe1"):
    r = api.client.post("/api/v1/attachments", headers=api.h(user),
                        data={"file": (__import__("io").BytesIO(PNG), "eir.png")},
                        content_type="multipart/form-data")
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def shift_in(api, user="taixe1", vehicle=1, **extra):
    body = {"vehicle_id": vehicle, "trailer_id": vehicle if vehicle <= 2 else None, "consent": True, **BAIXE, **extra}
    return api.post(user, "/api/v1/me/shift/check-in", json=body, idem=str(uuid.uuid4()))


def make_export(api, n=1, size="40HC"):
    r = api.post("dieudo", "/api/v1/orders", json={"kind": "EXPORT", "ref_no": f"BK{uuid.uuid4().hex[:6]}",
                                                    "customer_id": CUST, "shipping_line_id": MSK})
    assert r.status_code == 201, r.get_json()
    oid = r.get_json()["id"]
    for _ in range(n):
        r = api.post("dieudo", f"/api/v1/orders/{oid}/containers",
                     json={"size_type": size, "loc_a_id": LOC_ICD, "loc_b_id": LOC_KHO, "loc_c_id": LOC_CATLAI})
        assert r.status_code == 201, r.get_json()
    return oid


def run_trip(api, trip, user="taixe1"):
    """Tài xế nhận lệnh và chạy hết các chặng (ảnh khi bắt buộc)."""
    assert api.post(user, f"/api/v1/trips/{trip['id']}/accept").status_code == 200
    for lg in trip["legs"]:
        r = api.post(user, f"/api/v1/me/trips/{trip['id']}/milestone",
                     json={"leg_id": lg["id"], "action": "DONE", "photo_ids": [upload(api, user)]})
        assert r.status_code == 200, r.get_json()
    return r.get_json()


def test_container_check_digit():
    assert valid_container_no("CSQU3054383")
    assert not valid_container_no("CSQU3054384")
    assert not valid_container_no("ABC123")


def test_full_trip_flow(api):
    oid = make_export(api)
    r = api.post("dieudo", f"/api/v1/orders/{oid}/trips", json={})
    assert r.status_code == 201, r.get_json()
    trip = r.get_json()["items"][0]
    assert [lg["leg_type"] for lg in trip["legs"]] == ["PICKUP_EMPTY", "STUFFING", "DROP_FULL"]
    assert [lg["location_id"] for lg in trip["legs"]] == [LOC_ICD, LOC_KHO, LOC_CATLAI]

    # chế độ theo ca: chưa vào ca → không giao được
    assert api.patch("ketoan", "/api/v1/settings", json={"dispatch.mode": "SHIFT"}).status_code == 200
    r = api.post("dieudo", f"/api/v1/trips/{trip['id']}/assign", json={"driver_id": 1})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "NOT_AVAILABLE"

    # check-in lần đầu phải đồng ý thu vị trí
    r = api.post("taixe1", "/api/v1/me/shift/check-in", json={"vehicle_id": 1, **BAIXE}, idem=str(uuid.uuid4()))
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "CONSENT_REQUIRED"
    r = shift_in(api)
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["checkin_in_zone"] is True and r.get_json()["status"] == "OPEN"

    r = api.post("dieudo", f"/api/v1/trips/{trip['id']}/assign", json={"driver_id": 1})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["plate"] == "51C-123.45" and r.get_json()["trailer"] == "51R-001.11"
    # tài xế có thông báo lệnh mới
    notes = api.get("taixe1", "/api/v1/me/notifications").get_json()["items"]
    assert any(n["kind"] == "trip.assigned" for n in notes)

    assert api.post("taixe1", f"/api/v1/trips/{trip['id']}/accept").get_json()["status"] == "ACCEPTED"
    legs = trip["legs"]
    # sai thứ tự chặng
    r = api.post("taixe1", f"/api/v1/me/trips/{trip['id']}/milestone", json={"leg_id": legs[1]["id"], "action": "DONE"})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "LEG_ORDER"
    # thiếu ảnh
    r = api.post("taixe1", f"/api/v1/me/trips/{trip['id']}/milestone", json={"leg_id": legs[0]["id"], "action": "DONE"})
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "PHOTO_REQUIRED"
    no = cont_no()
    r = api.post("taixe1", f"/api/v1/me/trips/{trip['id']}/milestone",
                 json={"leg_id": legs[0]["id"], "action": "DONE", "photo_ids": [upload(api)], "container_no": no,
                       "seal_no": "ml123"}, idem=str(uuid.uuid4()))
    assert r.status_code == 200, r.get_json()
    t = r.get_json()
    assert t["status"] == "IN_PROGRESS" and t["containers"][0]["no"] == no and t["containers"][0]["seal"] == "ML123"
    # chặng đóng hàng không bắt buộc ảnh
    for action in ("ARRIVE", "ARRIVE", "DONE"):  # ARRIVE lặp lại vẫn OK
        r = api.post("taixe1", f"/api/v1/me/trips/{trip['id']}/milestone",
                     json={"leg_id": legs[1]["id"], "action": action})
        assert r.status_code == 200, r.get_json()
    r = api.post("taixe1", f"/api/v1/me/trips/{trip['id']}/milestone",
                 json={"leg_id": legs[2]["id"], "action": "DONE", "photo_ids": [upload(api)]})
    assert r.get_json()["status"] == "COMPLETED"

    # chi tiết chuyến có sự kiện + ảnh
    detail = api.get("truongca", f"/api/v1/trips/{trip['id']}").get_json()
    assert sum(len(e["photos"]) for e in detail["events"]) == 2
    photo_url = next(e["photos"][0]["url"] for e in detail["events"] if e["photos"])
    assert api.get("truongca", photo_url).status_code == 200
    assert api.get("taixe2", photo_url).status_code in (403, 404)

    # tài xế không duyệt được; điều độ không có quyền duyệt
    assert api.post("dieudo", f"/api/v1/trips/{trip['id']}/approve").status_code == 403
    prev = api.get("truongca", f"/api/v1/trips/{trip['id']}/pay-preview").get_json()
    assert Decimal(prev["total"]) == 800000 and prev["missing"] == []
    r = api.post("truongca", f"/api/v1/trips/{trip['id']}/approve")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["status"] == "APPROVED" and Decimal(r.get_json()["pay_total"]) == 800000

    # check-out
    r = api.post("taixe1", "/api/v1/me/shift/check-out", json={**BAIXE, "odo": 1000})
    assert r.status_code == 200 and r.get_json()["status"] == "CLOSED"
    summary = api.get("taixe1", "/api/v1/me/summary").get_json()
    assert summary["month_trips_done"] == 1 and Decimal(summary["month_trip_pay"]) == 800000


def test_out_of_zone_shift_needs_review(api):
    r = shift_in(api, lat=10.0, lng=105.0)
    assert r.status_code == 201
    s = r.get_json()
    assert s["checkin_in_zone"] is False and "ngoài điểm" in s["review_reason"]
    assert api.post("taixe1", "/api/v1/me/shift/check-out", json={"odo": 1000}).get_json()["status"] == "NEEDS_REVIEW"
    r = api.post("truongca", f"/api/v1/shifts/{s['id']}/review", json={"approve": True, "note": "đi từ nhà"})
    assert r.status_code == 200 and r.get_json()["status"] == "APPROVED"


def test_cannot_checkout_with_running_trip(api):
    oid = make_export(api)
    trip = api.post("dieudo", f"/api/v1/orders/{oid}/trips", json={}).get_json()["items"][0]
    shift_in(api)
    api.post("dieudo", f"/api/v1/trips/{trip['id']}/assign", json={"driver_id": 1})
    api.post("taixe1", f"/api/v1/trips/{trip['id']}/accept")
    api.post("taixe1", f"/api/v1/me/trips/{trip['id']}/milestone",
             json={"leg_id": trip["legs"][0]["id"], "action": "ARRIVE"})
    r = api.post("taixe1", "/api/v1/me/shift/check-out", json={"odo": 1000})
    assert r.status_code == 409


def test_price_missing_then_override(api):
    oid = make_export(api)
    trip = api.post("dieudo", f"/api/v1/orders/{oid}/trips", json={}).get_json()["items"][0]
    # tắt mọi giá
    for rate in api.get("ketoan", "/api/v1/res/trip-rates").get_json()["items"]:
        assert api.patch("ketoan", f"/api/v1/res/trip-rates/{rate['id']}", json={"active": False}).status_code == 200
    shift_in(api)
    api.post("dieudo", f"/api/v1/trips/{trip['id']}/assign", json={"driver_id": 1})
    run_trip(api, trip)
    r = api.post("truongca", f"/api/v1/trips/{trip['id']}/approve")
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "PRICE_NOT_FOUND"
    r = api.post("truongca", f"/api/v1/trips/{trip['id']}/override", json={"amount": 1234000})
    assert r.status_code == 422  # thiếu lý do
    r = api.post("truongca", f"/api/v1/trips/{trip['id']}/override", json={"amount": 1234000, "reason": "tuyến mới"})
    assert r.status_code == 200
    r = api.post("truongca", f"/api/v1/trips/{trip['id']}/approve")
    assert r.status_code == 200 and Decimal(r.get_json()["pay_total"]) == 1234000


def test_leg_scope_per_container(api):
    r = api.patch("ketoan", "/api/v1/settings", json={"pay.scope": "LEG"})
    assert r.status_code == 200, r.get_json()
    for lt, price in (("PICKUP_EMPTY", 100000), ("STUFFING", 200000), ("DROP_FULL", 150000)):
        r = api.post("ketoan", "/api/v1/res/trip-rates",
                     json={"rate_kind": "PAY", "scope": "LEG", "job_type": lt, "basis": "FLAT", "unit": "PER_CONTAINER",
                           "price": price, "valid_from": "2020-01-01"})
        assert r.status_code == 201, r.get_json()
    oid = make_export(api, n=2, size="20DC")
    order = api.get("dieudo", f"/api/v1/orders/{oid}").get_json()
    r = api.post("dieudo", "/api/v1/trips", json={"order_id": oid, "container_ids": [c["id"] for c in order["containers"]]})
    assert r.status_code == 201, r.get_json()
    trip = r.get_json()
    shift_in(api)
    api.post("dieudo", f"/api/v1/trips/{trip['id']}/assign", json={"driver_id": 1})
    run_trip(api, trip)
    prev = api.get("truongca", f"/api/v1/trips/{trip['id']}/pay-preview").get_json()
    assert Decimal(prev["total"]) == (100000 + 200000 + 150000) * 2
    assert len(prev["lines"]) == 3


def test_reject_and_reassign(api):
    oid = make_export(api)
    trip = api.post("dieudo", f"/api/v1/orders/{oid}/trips", json={}).get_json()["items"][0]
    shift_in(api)
    shift_in(api, user="taixe2", vehicle=2)
    api.post("dieudo", f"/api/v1/trips/{trip['id']}/assign", json={"driver_id": 1})
    assert api.post("taixe1", f"/api/v1/trips/{trip['id']}/reject", json={}).status_code == 422
    r = api.post("taixe1", f"/api/v1/trips/{trip['id']}/reject", json={"reason": "xe hỏng"})
    assert r.status_code == 200 and r.get_json()["status"] == "PLANNED"
    r = api.post("dieudo", f"/api/v1/trips/{trip['id']}/assign", json={"driver_id": 2})
    assert r.status_code == 200 and r.get_json()["plate"] == "51C-678.90"
    # tài xế 1 không còn thấy chuyến
    assert api.get("taixe1", f"/api/v1/trips/{trip['id']}").status_code == 404


def test_advance_expense_settlement(api):
    # vượt hạn mức trưởng ca (2 triệu) → trưởng ca không duyệt được
    big = api.post("taixe1", "/api/v1/advances", json={"amount": 5000000, "reason": "đi tỉnh"}).get_json()
    r = api.post("truongca", f"/api/v1/advances/{big['id']}/approve")
    assert r.status_code == 403 and r.get_json()["error"]["code"] == "OVER_LIMIT"
    assert api.post("quanly", f"/api/v1/advances/{big['id']}/approve").status_code == 200

    adv = api.post("taixe1", "/api/v1/advances", json={"amount": 1000000, "reason": "phí nâng hạ"}).get_json()
    assert api.post("thuquy", f"/api/v1/advances/{adv['id']}/pay").status_code == 409  # chưa duyệt
    assert api.post("truongca", f"/api/v1/advances/{adv['id']}/approve").status_code == 200
    assert api.post("truongca", f"/api/v1/advances/{adv['id']}/pay").status_code == 403
    r = api.post("thuquy", f"/api/v1/advances/{adv['id']}/pay", json={"method": "CASH"})
    assert r.status_code == 200 and r.get_json()["status"] == "PAID"
    assert Decimal(api.get("taixe1", "/api/v1/me/ledger").get_json()["balance"]) == 1000000

    # chi phí không ảnh → lỗi; có ảnh → chờ kế toán
    body = {"category_id": CAT_NANG, "spent_on": "2026-11-01", "total": 660000, "vat_rate": 10,
            "invoice_no": "0001234", "supplier_tax_code": "0300000001", "supplier_name": "Cảng Cát Lái"}
    assert api.post("taixe1", "/api/v1/expenses", json=body).status_code == 422
    r = api.post("taixe1", "/api/v1/expenses", json={**body, "photo_ids": [upload(api)]})
    assert r.status_code == 201, r.get_json()
    e = r.get_json()
    assert Decimal(e["amount_before_vat"]) == 600000 and Decimal(e["vat_amount"]) == 60000
    assert e["status"] == "SUBMITTED" and len(e["photos"]) == 1
    # trùng hóa đơn
    r = api.post("taixe1", "/api/v1/expenses", json={**body, "photo_ids": [upload(api)]})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "INVOICE_DUPLICATE"
    assert api.post("ketoan", f"/api/v1/expenses/{e['id']}/approve").status_code == 200

    r = api.post("ketoan", "/api/v1/settlements", json={"driver_id": 1, "expense_ids": [e["id"]]})
    assert r.status_code == 201, r.get_json()
    s = r.get_json()
    assert Decimal(s["balance_before"]) == 1000000 and Decimal(s["balance_after"]) == 340000
    # thu hoàn ứng phần còn lại
    r = api.post("thuquy", "/api/v1/ledger/1/cash", json={"amount": 340000, "direction": "REFUND", "note": "hoàn ứng"})
    assert r.status_code == 201, r.get_json()
    assert Decimal(api.get("ketoan", "/api/v1/ledger/1").get_json()["balance"]) == 0
    # chi phí đã giải trừ không duyệt lại được
    assert api.post("ketoan", f"/api/v1/expenses/{e['id']}/reject", json={"note": "x"}).status_code == 409


def test_payroll_trip_mode(api):
    oid = make_export(api)
    trip = api.post("dieudo", f"/api/v1/orders/{oid}/trips", json={}).get_json()["items"][0]
    shift_in(api)
    api.post("dieudo", f"/api/v1/trips/{trip['id']}/assign", json={"driver_id": 1})
    run_trip(api, trip)
    t = api.post("truongca", f"/api/v1/trips/{trip['id']}/approve").get_json()
    pid = t["period_id"]
    api.post("taixe1", "/api/v1/me/shift/check-out", json={**BAIXE, "odo": 1000})
    r = api.post("ketoan", f"/api/v1/payroll-periods/{pid}/mode", json={"mode": "TRIP"})
    assert r.status_code == 200 and r.get_json()["mode"] == "TRIP"
    # thưởng
    it = api.post("truongca", "/api/v1/pay-items", json={"driver_id": 1, "period_id": pid, "kind": "BONUS",
                                                          "amount": 200000, "reason": "chạy tốt"}).get_json()
    assert api.post("quanly", f"/api/v1/pay-items/{it['id']}/approve").status_code == 200

    r = api.post("ketoan", f"/api/v1/payroll-periods/{pid}/calculate")
    assert r.status_code == 200, r.get_json()
    rows = api.get("ketoan", f"/api/v1/payrolls?period_id={pid}").get_json()["items"]
    p1 = next(p for p in rows if p["driver_id"] == 1)
    lines = api.get("ketoan", f"/api/v1/payrolls/{p1['id']}/lines").get_json()
    groups = {ln["group"]: Decimal(ln["amount"]) for ln in lines["items"]}
    assert groups.get("TRIP") == 800000
    assert groups.get("ITEM") == 200000
    assert "BASE" in groups and "INSURANCE" in groups
    # đổi mode sau khi đã tổng hợp → bị chặn
    assert api.post("ketoan", f"/api/v1/payroll-periods/{pid}/mode", json={"mode": "QTY"}).status_code == 409
    # tài xế xem phiếu lương có dòng chi tiết
    slips = api.get("taixe1", "/api/v1/me/payslips").get_json()["items"]
    assert slips and any(ln["group"] == "TRIP" for ln in slips[0]["lines"])


def test_settings_and_resources_permissions(api):
    assert api.patch("dieudo", "/api/v1/settings", json={"pay.scope": "LEG"}).status_code == 403
    assert api.patch("ketoan", "/api/v1/settings", json={"pay.scope": "XYZ"}).status_code == 422
    assert api.patch("ketoan", "/api/v1/settings", json={"nope": 1}).status_code == 422
    r = api.post("dieudo", "/api/v1/res/customers", json={"code": "kh9", "name": "Khách 9"})
    assert r.status_code == 201 and r.get_json()["code"] == "KH9"
    assert api.post("taixe1", "/api/v1/res/customers", json={"code": "X", "name": "X"}).status_code == 403
    meta = api.get("ketoan", "/api/v1/res/trip-rates/meta").get_json()
    assert any(f["name"] == "price" for f in meta["fields"])


def test_dashboard_reports_and_alerts(api, app):
    oid = make_export(api)
    trip = api.post("dieudo", f"/api/v1/orders/{oid}/trips", json={}).get_json()["items"][0]
    shift_in(api)
    dash = api.get("dieudo", "/api/v1/dashboard/dispatch").get_json()
    assert dash["drivers_on_shift"] == 1 and dash["trips_by_status"].get("PLANNED") == 1
    assert api.get("dieudo", "/api/v1/tracking/live").status_code == 200
    api.post("dieudo", f"/api/v1/trips/{trip['id']}/assign", json={"driver_id": 1})
    run_trip(api, trip)
    api.post("truongca", f"/api/v1/trips/{trip['id']}/approve")
    assert len(api.get("ketoan", "/api/v1/reports/trip-margin").get_json()["items"]) == 1
    perf = api.get("ketoan", "/api/v1/reports/driver-performance").get_json()["items"]
    assert perf[0]["trips"] == 1
    cc = api.get("ketoan", f"/api/v1/reports/customer-cost?customer_id={CUST}&date_from=2020-01-01&date_to=2100-01-01")
    assert cc.status_code == 200 and len(cc.get_json()["rows"]) == 1

    # giấy tờ hết hạn → xe không check-in được, có cảnh báo
    r = api.post("quanly", "/api/v1/res/documents", json={"owner_type": "VEHICLE", "owner_id": 2,
                                                          "doc_type": "INSPECTION", "expires_on": "2020-01-01"})
    assert r.status_code == 201, r.get_json()
    r = shift_in(api, user="taixe2", vehicle=2)
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "NOT_AVAILABLE"
    with app.app_context():
        from tms.services import alerts_service

        out = alerts_service.run_all()
    assert out["document_expiry"] >= 1
    notes = api.get("quanly", "/api/v1/me/notifications").get_json()["items"]
    assert any(n["kind"] == "doc.expiry" for n in notes)


@pytest.mark.parametrize("bad", [{"kind": "XX"}, {"customer_id": 999}])
def test_order_validation(api, bad):
    body = {"kind": "EXPORT", "ref_no": "BK1", "customer_id": CUST, **bad}
    assert api.post("dieudo", "/api/v1/orders", json=body).status_code in (404, 422)


def test_team_scope_only_for_team_roles(app, api):
    from tms.common.errors import Unprocessable
    from tms.services import user_service

    with app.app_context():
        u = user_service.create_user("kt2", "Demo@1234x", "Kế toán 2", "ACCOUNTANT", [1])
        assert u.scopes == []  # kế toán thấy toàn bộ, không giữ đội
        with pytest.raises(Unprocessable):
            user_service.create_user("dd2", "Demo@1234x", "Điều độ 2", "DISPATCHER", [])
        d = user_service.create_user("dd3", "Demo@1234x", "Điều độ 3", "DISPATCHER", [1])
        assert [s.team_id for s in d.scopes] == [1]
        d = user_service.update_user(d.id, role="CASHIER")
        assert d.scopes == []


def test_checkout_requires_end_odo(api):
    shift_in(api, odo=600)
    r = api.post("taixe1", "/api/v1/me/shift/check-out", json={})
    assert r.status_code == 422, r.get_json()
    assert "Km" in str(r.get_json())
    assert api.post("taixe1", "/api/v1/me/shift/check-out", json={"odo": 500}).status_code == 422
    assert api.post("taixe1", "/api/v1/me/shift/check-out", json={"odo": 650}).status_code == 200


def test_reassign_blocks_leave_and_old_driver_loses_actions(app, api):
    from datetime import timedelta

    from tms.common.timeutil import business_date
    from tms.extensions import db
    from tms.models import LeaveRequest

    oid = make_export(api)
    trip = api.post("dieudo", f"/api/v1/orders/{oid}/trips", json={}).get_json()["items"][0]
    tid, legs = trip["id"], trip["legs"]
    assert api.post("dieudo", f"/api/v1/trips/{tid}/assign", json={"driver_id": 1}).status_code == 200
    assert api.post("taixe1", f"/api/v1/trips/{tid}/accept").status_code == 200
    r = api.post("taixe1", f"/api/v1/me/trips/{tid}/milestone",
                 json={"leg_id": legs[0]["id"], "action": "DONE", "photo_ids": [upload(api, "taixe1")]})
    assert r.status_code == 200, r.get_json()
    with app.app_context():  # tài xế 2 có đơn nghỉ đã duyệt hôm nay
        d = business_date()
        lv = LeaveRequest(driver_id=2, date_from=d - timedelta(days=1), date_to=d + timedelta(days=1),
                          leave_type="PAID", status="APPROVED")
        db.session.add(lv)
        db.session.commit()
        lv_id = lv.id
    r = api.post("dieudo", f"/api/v1/trips/{tid}/reassign", json={"driver_id": 2, "reason": "xe hỏng"})
    assert r.status_code == 409 and "nghỉ phép" in str(r.get_json())
    with app.app_context():
        db.session.delete(db.session.get(LeaveRequest, lv_id))
        db.session.commit()
    r = api.post("dieudo", f"/api/v1/trips/{tid}/reassign", json={"driver_id": 2, "reason": "xe hỏng"})
    assert r.status_code == 200, r.get_json()
    # tài xế cũ vẫn xem được nhưng không thao tác nữa
    got = api.get("taixe1", f"/api/v1/trips/{tid}").get_json()
    assert got["handed_over"] is True
    r = api.post("taixe1", f"/api/v1/me/trips/{tid}/milestone", json={"leg_id": legs[1]["id"], "action": "ARRIVE"})
    assert r.status_code == 409 and "HANDED_OVER" in str(r.get_json())
    r = api.post("taixe1", f"/api/v1/me/trips/{tid}/incident", json={"kind": "OTHER", "note": "x"})
    assert r.status_code == 409
    assert not [t for t in api.get("taixe1", "/api/v1/me/trips?active=1").get_json()["items"] if t["id"] == tid]
    assert api.get("taixe2", f"/api/v1/trips/{tid}").get_json()["handed_over"] is False


def test_leg_orders_pickup_and_drop(app, api):
    """Lệnh lấy + lệnh hạ gộp vào 1 chuyến; lệnh hạ bổ sung sau khi giao, tài xế nhận thông báo và xem được."""
    from tms.extensions import db
    from tms.models import Notification, User
    from tms.services import dispatch_service

    with app.app_context():
        admin = db.session.scalar(db.select(User).where(User.username == "dieudo"))
        cust = db.session.execute(db.text("select id from customers limit 1")).scalar()
        r = dispatch_service.quick_dispatch(admin, "EXPORT", "BKLEG001", cust, [{"size_type": "40HC", "qty": 2}],
                                            driver_id=1, pickup_order={"no": "CR-123", "pin": "PIN9"})
        trips = [t.id for t in r["trips"]]
        assert len(trips) == 2
    t = api.get("taixe1", f"/api/v1/trips/{trips[0]}").get_json()
    pick, drop = t["legs"][0], t["legs"][-1]
    assert pick["order_label"] == "Lệnh cấp rỗng" and pick["order_no"] == "CR-123" and pick["order_pin"] == "PIN9"
    assert drop["order_label"] == "Lệnh hạ hàng" and drop["order_no"] is None
    with app.app_context():
        admin = db.session.scalar(db.select(User).where(User.username == "dieudo"))
        before = db.session.scalar(db.select(db.func.count(Notification.id)))
        dispatch_service.set_leg_order(admin, trips[0], drop["id"], {"no": "HH-777", "pin": "E55"})
        assert db.session.scalar(db.select(db.func.count(Notification.id))) == before + 1
    t = api.get("taixe1", f"/api/v1/trips/{trips[0]}").get_json()
    assert t["legs"][-1]["order_no"] == "HH-777"
    assert api.get("taixe1", f"/api/v1/trips/{trips[1]}").get_json()["legs"][0]["order_no"] == "CR-123"
    # tài xế không sửa lệnh được
    with app.app_context():
        drv = db.session.scalar(db.select(User).where(User.username == "taixe1"))
        import pytest

        from tms.common.errors import Forbidden
        with pytest.raises(Forbidden):
            dispatch_service.set_leg_order(drv, trips[0], drop["id"], {"no": "X"})


def test_trip_messages_between_dispatch_and_driver(app, api):
    """Tin nhắn trong chuyến: điều độ nhắn -> tài xế nhận thông báo, đọc được; tài xế trả lời -> điều độ nhận."""
    from tms.extensions import db
    from tms.models import Notification, User
    from tms.services import dispatch_service

    with app.app_context():
        dd = db.session.scalar(db.select(User).where(User.username == "dieudo"))
        cust = db.session.execute(db.text("select id from customers limit 1")).scalar()
        r = dispatch_service.quick_dispatch(dd, "EXPORT", "BKMSG001", cust, [{"size_type": "40HC", "qty": 1}], driver_id=1)
        tid = r["trips"][0].id
    r = api.post("dieudo", f"/api/v1/trips/{tid}/messages", json={"text": "Đổi sang cổng 3"})
    assert r.status_code == 201, r.get_json()
    items = api.get("taixe1", f"/api/v1/trips/{tid}/messages").get_json()["items"]
    assert items[0]["text"] == "Đổi sang cổng 3" and not items[0]["mine"]
    assert api.post("taixe1", f"/api/v1/trips/{tid}/messages", json={"text": "Dạ"}).status_code == 201
    with app.app_context():
        kinds = [n.kind for n in db.session.scalars(db.select(Notification))]
        assert kinds.count("trip.message") >= 2
    assert api.post("taixe1", f"/api/v1/trips/{tid}/messages", json={"text": ""}).status_code == 422
