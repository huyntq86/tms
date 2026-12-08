"""Lệnh điều độ một bước, tài xế nhận thông báo / chạy chặng, lãi lỗ chuyến, bảng giá theo km và tải trọng."""

import uuid
from decimal import Decimal

from .test_v2_flow import CUST, LOC_CATLAI, LOC_ICD, LOC_KHO, MSK, cont_no, run_trip, shift_in


def _rate(api, **kw):
    body = {"rate_kind": "REVENUE", "scope": "TRIP", "job_type": "ANY", "basis": "FLAT", "unit": "PER_TRIP",
            "valid_from": "2020-01-01", "active": True, **kw}
    r = api.post("ketoan", "/api/v1/res/trip-rates", json=body)
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def _quick(api, kind="EXPORT", **kw):
    body = {"kind": kind, "ref_no": f"BK{uuid.uuid4().hex[:6]}", "customer_id": CUST, "shipping_line_id": MSK,
            "containers": [{"size_type": "40HC", "weight_kg": 22000}],
            "loc_a_id": LOC_ICD, "loc_b_id": LOC_KHO, "loc_c_id": LOC_CATLAI, "driver_id": 1, **kw}
    return api.post("dieudo", "/api/v1/dispatch/quick", json=body)


def test_quick_dispatch_export_and_import(api):
    assert shift_in(api).status_code == 201
    r = _quick(api, containers=[{"size_type": "40HC", "container_no": cont_no(), "weight_kg": 22000}])
    assert r.status_code == 201, r.get_json()
    d = r.get_json()
    t = d["trips"][0]
    assert d["order"]["kind"] == "EXPORT" and len(d["assigned"]) == 1 and not d["problems"]
    assert t["status"] == "ASSIGNED" and [lg["leg_type"] for lg in t["legs"]] == ["PICKUP_EMPTY", "STUFFING",
                                                                                   "DROP_FULL"]
    # tài xế nhận thông báo lệnh mới
    notes = api.get("taixe1", "/api/v1/me/notifications").get_json()["items"]
    assert any(n["kind"] == "trip.assigned" and t["code"] in n["title"] for n in notes)
    # nhập: lấy hàng → rút hàng → trả rỗng; 2 cont không số, chưa giao tài xế
    r = _quick(api, kind="IMPORT", driver_id=None, containers=[{"size_type": "20DC", "qty": 2}])
    d = r.get_json()
    assert r.status_code == 201 and len(d["trips"]) == 2 and d["assigned"] == []
    assert [lg["label"] for lg in d["trips"][0]["legs"]] == ["Lấy hàng", "Rút hàng / giao hàng", "Trả rỗng"]
    # ghép 2 cont một chuyến
    r = _quick(api, kind="IMPORT", driver_id=None, per_container=False, containers=[{"size_type": "20DC", "qty": 2}])
    assert len(r.get_json()["trips"]) == 1 and len(r.get_json()["trips"][0]["containers"]) == 2
    # chế độ theo ca, tài xế ngoài ca: đơn vẫn tạo, báo chưa giao được
    api.patch("ketoan", "/api/v1/settings", json={"dispatch.mode": "SHIFT"})
    r = _quick(api, driver_id=2)
    assert r.status_code == 201 and r.get_json()["problems"] and r.get_json()["assigned"] == []
    # kế toán không tạo lệnh điều độ
    assert api.post("ketoan", "/api/v1/dispatch/quick", json={"kind": "EXPORT", "ref_no": "X", "customer_id": CUST}) \
        .status_code == 403


def test_web_quick_dispatch_form(api, client):
    from .test_admin_web import _csrf, _web_login

    _web_login(client, "dieudo")
    token = _csrf(client, "/admin/dispatch/new")
    r = client.post("/admin/dispatch/new", data={
        "_csrf": token, "kind": "EXPORT", "ref_no": "BKWEB01", "customer_id": CUST, "c_size": ["40HC", ""],
        "c_qty": ["2", "1"], "c_no": ["", ""], "c_weight": ["", ""], "loc_a_id": LOC_ICD, "loc_b_id": LOC_KHO,
        "loc_c_id": LOC_CATLAI}, headers={"Referer": "/admin/dispatch/new"})
    assert r.status_code == 302 and "/admin/orders/" in r.headers["Location"]
    assert "BKWEB01" in client.get(r.headers["Location"]).get_data(as_text=True)


def test_km_band_and_profit(api, client):
    # giá bán theo bậc km (quãng đường tự ước tính từ tọa độ ICD → kho → Cát Lái ≈ 67 km)
    _rate(api, km_from=0, km_to=50, price=2000000)
    _rate(api, km_from=50, km_to=100, price=3000000)
    assert shift_in(api).status_code == 201
    t = _quick(api).get_json()["trips"][0]
    rows = api.get("ketoan", "/api/v1/reports/profit").get_json()["rows"]
    row = next(x for x in rows if x["trip"] == t["code"])
    assert 55 < row["km"] < 80 and Decimal(row["revenue"]) == 3000000 and row["revenue_estimated"]
    assert Decimal(row["driver_pay"]) == 800000
    # tài xế chạy xong, kê chi phí → lãi lỗ cập nhật
    run_trip(api, t)
    cats = {c["name"]: c["id"] for c in api.get("taixe1", "/api/v1/expense-categories").get_json()["items"]}
    api.post("taixe1", "/api/v1/expenses", json={"category_id": cats["Phí lưu bãi"], "spent_on": "2026-12-02",
                                                 "total": 200000, "trip_id": t["id"], "has_invoice": False,
                                                 "note": "lưu bãi"})
    api.post("taixe1", "/api/v1/expenses", json={"category_id": cats["Chi hộ khách hàng"], "spent_on": "2026-12-02",
                                                 "total": 999000, "trip_id": t["id"], "has_invoice": False,
                                                 "note": "chi hộ"})
    rep = api.get("ketoan", "/api/v1/reports/profit").get_json()
    row = next(x for x in rep["rows"] if x["trip"] == t["code"])
    assert Decimal(row["expenses_pending"]) == 200000 and Decimal(row["rebill"]) == 999000
    assert Decimal(row["profit"]) == 3000000 - Decimal(row["driver_pay"]) - 200000
    assert int(rep["total"]["trips"].split(".")[0]) >= 1
    # quyền: điều độ không xem lãi lỗ; web trang lãi lỗ + tổng quan
    assert api.get("dieudo", "/api/v1/reports/profit").status_code == 403
    from .test_admin_web import _web_login

    _web_login(client, "ketoan")
    html = client.get("/admin/profit").get_data(as_text=True)
    assert t["code"] in html and "3.000.000" in html
    assert "Lãi / lỗ hôm nay" in client.get("/admin/att-overview").get_data(as_text=True)
    assert "Báo cáo" in client.get("/admin/").get_data(as_text=True)
    assert client.get("/admin/profit?export=xlsx").status_code == 200


def test_weight_rate_per_ton(api):
    _rate(api, job_type="IMPORT", unit="PER_TON", weight_from_kg=20000, weight_to_kg=30000, price=120000)
    r = _quick(api, kind="IMPORT", driver_id=None, containers=[{"size_type": "40HC", "weight_kg": 25000}])
    t = r.get_json()["trips"][0]
    row = next(x for x in api.get("ketoan", "/api/v1/reports/profit").get_json()["rows"] if x["trip"] == t["code"])
    assert Decimal(row["revenue"]) == 3000000  # 25 tấn × 120.000
    # bậc sai (đến <= từ) bị từ chối
    r = api.post("ketoan", "/api/v1/res/trip-rates", json={"rate_kind": "REVENUE", "scope": "TRIP", "job_type": "ANY",
                                                            "basis": "FLAT", "unit": "PER_TRIP", "price": 1,
                                                            "valid_from": "2020-01-01", "km_from": 50, "km_to": 10})
    assert r.status_code == 422


def test_admin_sees_operations(api):
    keys = {i["key"] for i in api.get("admin", "/api/v1/me/menu").get_json()["items"]}
    assert {"dispatch_new", "orders", "trips", "expenses", "settlement_requests", "profit"} <= keys
    assert api.get("admin", "/api/v1/reports/profit").status_code == 200
    # Quản trị là quyền cao nhất: có mọi quyền trừ quyền định danh tài xế
    from tms.common.rbac import ALL_PERMS, IDENTITY_PERMS

    perms = set(api.get("admin", "/api/v1/auth/me").get_json()["permissions"])
    assert perms == ALL_PERMS - IDENTITY_PERMS


def test_dispatch_options_for_native_form(api):
    r = api.get("dieudo", "/api/v1/dispatch/options")
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d["customers"] and d["locations"] and "40HC" in d["sizes"]
    assert {"id", "label", "kind"} <= set(d["locations"][0])
    assert isinstance(d["can_force"], bool)
    assert api.get("ketoan", "/api/v1/dispatch/options").status_code == 403
    # bộ lọc chi phí theo loại chứng từ / quản lý duyệt
    for q in ("doc=invoice", "doc=no_invoice", "mgr=PENDING"):
        assert api.get("ketoan", f"/api/v1/expenses?{q}").status_code == 200
