"""Giải trừ chi phí tài xế: có hóa đơn / ngoài hóa đơn (quản lý duyệt), phiếu đề nghị giải trừ lập trên app."""

from decimal import Decimal

from .test_driver_trip_v5 import _assigned_trip
from .test_v2_flow import cont_no, upload


def _cats(api):
    return {c["name"]: c["id"] for c in api.get("taixe1", "/api/v1/expense-categories").get_json()["items"]}


def _exp(api, trip_id, cat, total, **kw):
    body = {"category_id": cat, "spent_on": "2026-12-02", "total": total, "trip_id": trip_id, **kw}
    return api.post("taixe1", "/api/v1/expenses", json=body)


def test_invoice_and_no_invoice_rules(api):
    trip = _assigned_trip(api)
    api.post("taixe1", f"/api/v1/trips/{trip['id']}/accept")
    c = _cats(api)
    # có hóa đơn: bắt buộc số hóa đơn và ảnh / PDF hóa đơn
    r = _exp(api, trip["id"], c["Phí lưu bãi"], 200000, has_invoice=True, photo_ids=[upload(api)])
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "INVOICE_REQUIRED"
    r = _exp(api, trip["id"], c["Phí lưu bãi"], 200000, has_invoice=True, invoice_no="0000123")
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "PHOTO_REQUIRED"
    inv = _exp(api, trip["id"], c["Phí lưu bãi"], 200000, has_invoice=True, invoice_no="0000123",
               invoice_date="2026-12-02", photo_ids=[upload(api)]).get_json()
    assert inv["has_invoice"] and inv["mgr_status"] is None
    # ngoài hóa đơn: bắt buộc diễn giải; chứng từ không bắt buộc; chờ quản lý duyệt
    r = _exp(api, trip["id"], c["Phí cắt máng"], 100000, has_invoice=False)
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "NOTE_REQUIRED"
    no = _exp(api, trip["id"], c["Phí cắt máng"], 100000, has_invoice=False, note="Cắt máng tại bãi, không xuất HĐ")
    assert no.status_code == 201, no.get_json()
    no = no.get_json()
    assert not no["has_invoice"] and no["mgr_status"] == "PENDING"
    assert any(n["kind"] == "expense.mgr" for n in api.get("quanly", "/api/v1/me/notifications").get_json()["items"])
    # kế toán chưa duyệt được khi quản lý chưa duyệt
    r = api.post("ketoan", f"/api/v1/expenses/{no['id']}/approve")
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "MGR_PENDING"
    assert api.post("ketoan", f"/api/v1/expenses/{no['id']}/mgr-approve").status_code == 403
    assert api.post("quanly", f"/api/v1/expenses/{no['id']}/mgr-reject").status_code == 422  # thiếu lý do
    assert api.post("quanly", f"/api/v1/expenses/{no['id']}/mgr-approve", json={"note": "ok"}).status_code == 200
    assert api.post("ketoan", f"/api/v1/expenses/{no['id']}/approve").status_code == 200


def test_settlement_request_flow(api, client):
    trip = _assigned_trip(api)
    api.post("taixe1", f"/api/v1/trips/{trip['id']}/accept")
    cid = trip["containers"][0]["id"]
    api.post("taixe1", f"/api/v1/me/trips/{trip['id']}/containers/{cid}", json={"container_no": cont_no()})
    c = _cats(api)
    a = _exp(api, trip["id"], c["Phí nâng cont (Lo-lo nâng)"], 500000, has_invoice=True, invoice_no="0009",
             photo_ids=[upload(api)]).get_json()
    b = _exp(api, trip["id"], c["Phí kiểm hóa / soi chiếu"], 300000, has_invoice=False, note="Bồi dưỡng kiểm hóa",
             photo_ids=[upload(api)]).get_json()
    x = _exp(api, trip["id"], c["Phí lưu kho"], 100000, has_invoice=False, note="Lưu kho 1 ngày").get_json()

    # tài xế lập phiếu đề nghị giải trừ cho chuyến: tự gom các khoản, số cont, số tiền đề nghị
    r = api.post("taixe1", "/api/v1/me/settlement-requests",
                 json={"trip_id": trip["id"], "requested_total": 950000, "note": "Giải trừ chuyến",
                       "photo_ids": [upload(api)]})
    assert r.status_code == 201, r.get_json()
    req = r.get_json()
    assert req["code"].startswith("DN") and req["container_nos"] == cont_no()
    assert Decimal(req["declared_total"]) == 900000 and Decimal(req["difference"]) == 50000
    assert Decimal(req["invoice_total"]) == 500000 and Decimal(req["no_invoice_total"]) == 400000
    assert len(req["expenses"]) == 3 and len(req["photos"]) == 1
    # khoản đã vào phiếu không lập phiếu khác được
    r = api.post("taixe1", "/api/v1/me/settlement-requests", json={"expense_ids": [a["id"]]})
    assert r.status_code == 409
    s = api.get("taixe1", f"/api/v1/me/trips/{trip['id']}/expenses").get_json()
    assert s["open_expense_ids"] == [] and s["requests"][0]["code"] == req["code"]
    assert any(n["kind"] == "settlement.request" for n in api.get("ketoan", "/api/v1/me/notifications")
               .get_json()["items"])

    url = f"/api/v1/settlement-requests/{req['id']}"
    # chưa kiểm tra hết → chưa giải trừ được
    r = api.post("ketoan", f"{url}/settle")
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "NOT_REVIEWED"
    assert api.post("ketoan", f"/api/v1/expenses/{a['id']}/approve").status_code == 200
    assert api.post("quanly", f"/api/v1/expenses/{b['id']}/mgr-approve").status_code == 200
    assert api.post("ketoan", f"/api/v1/expenses/{b['id']}/approve").status_code == 200
    assert api.post("quanly", f"/api/v1/expenses/{x['id']}/mgr-reject", json={"note": "không có căn cứ"}) \
        .status_code == 200
    # web: danh sách, chi tiết, bản in
    from .test_admin_web import _web_login

    _web_login(client, "ketoan")
    assert req["code"] in client.get("/admin/settlement-requests").get_data(as_text=True)
    html = client.get(f"/admin/settlement-requests/{req['id']}").get_data(as_text=True)
    assert "Ngoài HĐ" in html and "Giải trừ" in html
    pr = client.get(f"/admin/settlement-requests/{req['id']}/print").get_data(as_text=True)
    assert "PHIẾU GIẢI TRỪ CHI PHÍ" in pr and cont_no() in pr

    r = api.post("ketoan", f"{url}/settle", json={"resolution": "CARRY"})
    assert r.status_code == 200, r.get_json()
    done = r.get_json()
    assert done["status"] == "SETTLED" and Decimal(done["approved_total"]) == 800000 and done["settlement_code"]
    assert {e["status"] for e in done["expenses"]} == {"SETTLED", "REJECTED"}
    assert api.post("taixe1", f"{url}/cancel").status_code == 409
    mine = api.get("taixe1", "/api/v1/settlement-requests").get_json()["items"]
    assert mine[0]["status"] == "SETTLED"
    assert api.get("taixe2", url).status_code == 404


def test_return_and_cancel_request(api):
    trip = _assigned_trip(api)
    api.post("taixe1", f"/api/v1/trips/{trip['id']}/accept")
    c = _cats(api)
    e = _exp(api, trip["id"], c["Phí lưu bãi"], 150000, has_invoice=False, note="lưu bãi").get_json()
    req = api.post("taixe1", "/api/v1/me/settlement-requests", json={"expense_ids": [e["id"]]}).get_json()
    assert req["trip_id"] == trip["id"]
    assert api.post("ketoan", f"/api/v1/settlement-requests/{req['id']}/return").status_code == 422
    r = api.post("ketoan", f"/api/v1/settlement-requests/{req['id']}/return", json={"note": "thiếu biên nhận"})
    assert r.get_json()["status"] == "RETURNED"
    # khoản được gỡ ra, lập lại phiếu mới rồi tự hủy
    req2 = api.post("taixe1", "/api/v1/me/settlement-requests", json={"expense_ids": [e["id"]]}).get_json()
    assert api.post("taixe1", f"/api/v1/settlement-requests/{req2['id']}/cancel").get_json()["status"] == "CANCELLED"
    assert api.post("taixe1", "/api/v1/me/settlement-requests", json={"expense_ids": [e["id"]]}).status_code == 201
