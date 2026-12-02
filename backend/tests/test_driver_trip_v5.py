"""Tài xế: quét / cập nhật số cont trong chuyến, chi phí từng chuyến kèm hồ sơ, bộ loại phí cảng mặc định."""

from decimal import Decimal

from .test_v2_flow import cont_no, make_export, shift_in, upload


def _assigned_trip(api):
    oid = make_export(api)
    trip = api.post("dieudo", f"/api/v1/orders/{oid}/trips", json={}).get_json()["items"][0]
    assert shift_in(api).status_code == 201
    assert api.post("dieudo", f"/api/v1/trips/{trip['id']}/assign", json={"driver_id": 1}).status_code == 200
    return trip


def test_default_port_fee_categories(api):
    names = {c["name"] for c in api.get("taixe1", "/api/v1/expense-categories").get_json()["items"]}
    for want in ("Phí kiểm hóa / soi chiếu", "Phí cắt máng", "Phí cắt kéo", "Phí lưu kho", "Phí lưu bãi",
                 "Phí nâng cont (Lo-lo nâng)", "Phí hạ cont (Lo-lo hạ)"):
        assert want in names


def test_driver_scans_container_no(api):
    trip = _assigned_trip(api)
    cid = trip["containers"][0]["id"]
    url = f"/api/v1/me/trips/{trip['id']}/containers/{cid}"
    # chưa nhận lệnh: không sửa được
    assert api.post("taixe1", url, json={"container_no": cont_no()}).status_code == 409
    assert api.post("taixe1", f"/api/v1/trips/{trip['id']}/accept").status_code == 200
    # sai số kiểm tra (check digit)
    bad = cont_no()[:-1] + str((int(cont_no()[-1]) + 1) % 10)
    assert api.post("taixe1", url, json={"container_no": bad}).status_code == 422
    r = api.post("taixe1", url, json={"container_no": cont_no().lower(), "seal_no": "ml123",
                                      "photo_ids": [upload(api)]})
    assert r.status_code == 200, r.get_json()
    c = r.get_json()["containers"][0]
    assert c["no"] == cont_no() and c["seal"] == "ML123"
    # sửa số cũ → điều độ được báo
    r = api.post("taixe1", url, json={"container_no": cont_no(serial="654321")})
    assert r.status_code == 200
    notes = api.get("dieudo", "/api/v1/me/notifications").get_json()["items"]
    assert any(n["kind"] == "trip.container" for n in notes)
    # tài xế khác không sửa được
    assert api.post("taixe2", url, json={"container_no": cont_no()}).status_code == 404


def test_trip_expenses_summary(api):
    trip = _assigned_trip(api)
    assert api.post("taixe1", f"/api/v1/trips/{trip['id']}/accept").status_code == 200
    cats = {c["name"]: c["id"] for c in api.get("taixe1", "/api/v1/expense-categories").get_json()["items"]}
    for name, amount in [("Phí kiểm hóa / soi chiếu", 300000), ("Phí lưu bãi", 150000), ("Phí lưu bãi", 50000)]:
        r = api.post("taixe1", "/api/v1/expenses", json={"category_id": cats[name], "spent_on": "2026-12-02",
                                                         "total": amount, "trip_id": trip["id"],
                                                         "photo_ids": [upload(api)]})
        assert r.status_code == 201, r.get_json()
        assert r.get_json()["container_no"] is None or r.get_json()["trip_id"] == trip["id"]
    # container không thuộc chuyến bị từ chối
    r = api.post("taixe1", "/api/v1/expenses", json={"category_id": cats["Phí lưu bãi"], "spent_on": "2026-12-02",
                                                     "total": 1000, "trip_id": trip["id"], "container_id": 999999,
                                                     "photo_ids": [upload(api)]})
    assert r.status_code == 422
    s = api.get("taixe1", f"/api/v1/me/trips/{trip['id']}/expenses").get_json()
    assert Decimal(s["total"]) == 500000 and len(s["items"]) == 3
    by = {g["category"]: g for g in s["by_category"]}
    assert by["Phí lưu bãi"]["count"] == 2 and Decimal(by["Phí lưu bãi"]["total"]) == 200000
    assert all(len(e["photos"]) == 1 for e in s["items"])
    assert api.get("taixe2", f"/api/v1/me/trips/{trip['id']}/expenses").status_code == 404


def test_web_trip_detail_shows_expenses(api, client):
    from .test_admin_web import _web_login

    trip = _assigned_trip(api)
    assert api.post("taixe1", f"/api/v1/trips/{trip['id']}/accept").status_code == 200
    cats = {c["name"]: c["id"] for c in api.get("taixe1", "/api/v1/expense-categories").get_json()["items"]}
    api.post("taixe1", "/api/v1/expenses", json={"category_id": cats["Phí cắt máng"], "spent_on": "2026-12-02",
                                                 "total": 120000, "trip_id": trip["id"], "photo_ids": [upload(api)]})
    _web_login(client, "dieudo")
    html = client.get(f"/admin/trips/{trip['id']}").get_data(as_text=True)
    assert "Phí cắt máng" in html and "120.000" in html and "/admin/attachments/" in html
