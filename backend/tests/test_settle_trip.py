"""Kế toán giải trừ chi phí theo chuyến (đối chiếu lệnh điều độ) và dashboard chi phí cho quản lý."""

import re
from datetime import timedelta

from tms.common.timeutil import business_date

from .test_admin_web import _web_login
from .test_driver_trip_v5 import _assigned_trip
from .test_settlement_request import _cats
from .test_v2_flow import cont_no, upload


def _exp(api, trip_id, cat, total, day, **kw):
    r = api.post("taixe1", "/api/v1/expenses",
                 json={"category_id": cat, "spent_on": day.isoformat(), "total": total, "trip_id": trip_id, **kw})
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def _csrf(page):
    return re.search(rb'name="_csrf" value="([^"]+)"', page.data).group(1).decode()


def test_settle_trip_flow_and_dashboard(app, api, client):
    trip = _assigned_trip(api)
    tid = trip["id"]
    api.post("taixe1", f"/api/v1/trips/{tid}/accept")
    cid = trip["containers"][0]["id"]
    api.post("taixe1", f"/api/v1/me/trips/{tid}/containers/{cid}", json={"container_no": cont_no()})
    c = _cats(api)
    today = business_date()
    clean = _exp(api, tid, c["Phí lưu bãi"], 200000, today, has_invoice=True, invoice_no="CL001",
                 supplier_tax_code="0301234567", photo_ids=[upload(api)])
    old = _exp(api, tid, c["Phí lưu bãi"], 150000, today - timedelta(days=10), has_invoice=True, invoice_no="CL002",
               supplier_tax_code="0301234567", photo_ids=[upload(api)])
    noinv = _exp(api, tid, c["Phí cắt máng"], 100000, today, has_invoice=False, note="Cắt máng không HĐ")

    _web_login(client, "ketoan")
    lst = client.get("/admin/settle/trips")
    assert lst.status_code == 200 and trip["code"].encode() in lst.data
    page = client.get(f"/admin/settle/trips/{tid}")
    assert page.status_code == 200
    html = page.data.decode()
    assert "Kế hoạch điều độ" in html and "trước khi nhận lệnh" in html  # khoản chi ngày cũ bị cảnh báo
    assert "Chờ kế toán kiểm tra" in html

    # duyệt nhanh: chỉ khoản sạch được duyệt; khoản ngày cũ (cảnh báo) và ngoài HĐ (chờ QL) giữ nguyên
    r = client.post(f"/admin/settle/trips/{tid}", data={"_csrf": _csrf(page), "action": "approve_clean"})
    assert r.status_code == 302
    st = {e["id"]: e["status"] for e in api.get("ketoan", f"/api/v1/expenses?trip_id={tid}").get_json()["items"]}
    assert st[clean["id"]] == "APPROVED" and st[old["id"]] == "SUBMITTED" and st[noinv["id"]] == "SUBMITTED"

    # còn khoản chưa kiểm tra -> không giải trừ được
    page = client.get(f"/admin/settle/trips/{tid}")
    client.post(f"/admin/settle/trips/{tid}", data={"_csrf": _csrf(page), "action": "settle"})
    assert st == {e["id"]: e["status"] for e in api.get("ketoan", f"/api/v1/expenses?trip_id={tid}").get_json()["items"]}

    assert api.post("quanly", f"/api/v1/expenses/{noinv['id']}/mgr-approve", json={"note": "ok"}).status_code == 200
    assert api.post("ketoan", f"/api/v1/expenses/{noinv['id']}/approve").status_code == 200
    assert api.post("ketoan", f"/api/v1/expenses/{old['id']}/reject", json={"note": "Sai ngày"}).status_code == 200

    page = client.get(f"/admin/settle/trips/{tid}")
    assert "Sẵn sàng giải trừ" in page.data.decode()
    r = client.post(f"/admin/settle/trips/{tid}", data={"_csrf": _csrf(page), "action": "settle", "resolution": "CARRY"})
    assert r.status_code == 302
    items = api.get("ketoan", f"/api/v1/expenses?trip_id={tid}").get_json()["items"]
    st = {e["id"]: e["status"] for e in items}
    assert st == {clean["id"]: "SETTLED", old["id"]: "REJECTED", noinv["id"]: "SETTLED"}
    assert "Đã giải trừ xong" in client.get(f"/admin/settle/trips/{tid}").data.decode()
    assert client.get(f"/admin/settle/trips/{tid}/print").status_code == 200

    # dashboard cho quản lý / giám đốc
    for user in ("quanly", "admin"):
        c2 = app.test_client()
        _web_login(c2, user)
        for q in ("", "?range=7", "?range=month", "?range=last_month"):
            d = c2.get("/admin/cost-dashboard" + q)
            assert d.status_code == 200, (user, q)
        assert "Dashboard chi phí" in d.data.decode()
    # tài xế không vào được
    c3 = app.test_client()
    _web_login(c3, "taixe1")
    assert c3.get("/admin/settle/trips").status_code == 302
