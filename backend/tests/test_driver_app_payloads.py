"""Mô phỏng đúng dữ liệu app tài xế gửi lên (giờ máy không kèm múi giờ, trường client_at thừa, gửi lại khi mất mạng)."""

from datetime import datetime, timedelta

from .test_dispatch_profit import _quick
from .test_v2_flow import BAIXE, cont_no, shift_in, upload

FIX = {"lat": 10.8001, "lng": 106.7501, "accuracy_m": 8.0, "mock_location": False}


def _naive_now(minutes=0):
    """Giờ máy điện thoại kiểu cũ: giờ Việt Nam, không kèm múi giờ (DateTime.now().toIso8601String())."""
    return (datetime.utcnow() + timedelta(hours=7, minutes=minutes)).isoformat()


def test_driver_day_with_app_payloads(api):
    assert shift_in(api).status_code == 201
    # vị trí trong ca: giờ không múi giờ (app cũ) và giờ UTC (app mới) đều được ghi nhận
    r = api.post("taixe1", "/api/v1/me/locations",
                 json={"points": [{**FIX, "at": _naive_now(-1)}, {**FIX, "at": datetime.utcnow().isoformat() + "Z"}]})
    assert r.status_code in (200, 201) and r.get_json()["saved"] == 2  # trước đây bị bỏ qua: 0
    t = _quick(api).get_json()["trips"][0]
    assert api.post("taixe1", f"/api/v1/trips/{t['id']}/accept").status_code == 200
    legs = t["legs"]
    # báo chặng y như app (outbox thêm client_at giờ máy không múi giờ)
    for lg in legs:
        for action in ("ARRIVE", "DONE"):
            body = {"leg_id": lg["id"], "action": action, **FIX, "client_at": _naive_now()}
            if action == "DONE":
                body["photo_ids"] = [upload(api)]
            if lg["leg_type"] == "PICKUP_EMPTY" and action == "DONE":
                body.update(container_no=cont_no(), seal_no="SL001")
            r = api.post("taixe1", f"/api/v1/me/trips/{t['id']}/milestone", json=body,
                         idem=f"{lg['id']}-{action}")
            last = body
            assert r.status_code == 200, r.get_json()
    done = r.get_json()
    assert done["status"] == "COMPLETED"
    # gửi lại cùng khóa (mất mạng rồi gửi lại): không lỗi, không ghi trùng
    r = api.post("taixe1", f"/api/v1/me/trips/{t['id']}/milestone", json=last, idem=f"{legs[-1]['id']}-DONE")
    assert r.status_code == 200 and r.get_json()["status"] == "COMPLETED"
    # số cont, chi phí, phiếu giải trừ, sự cố: đều có client_at thừa
    cid = done["containers"][0]["id"]
    assert api.post("taixe1", f"/api/v1/me/trips/{t['id']}/containers/{cid}",
                    json={"seal_no": "SL002", "client_at": _naive_now(), "photo_ids": []}).status_code == 200
    cats = {c["name"]: c["id"] for c in api.get("taixe1", "/api/v1/expense-categories").get_json()["items"]}
    r = api.post("taixe1", "/api/v1/expenses", json={
        "category_id": cats["Phí hạ cont (Lo-lo hạ)"], "spent_on": datetime.utcnow().date().isoformat(),
        "total": 550000, "vat_rate": 10, "payment_source": "ADVANCE", "trip_id": t["id"], "has_invoice": True,
        "invoice_no": "0012345", "invoice_date": datetime.utcnow().date().isoformat(),
        "photo_ids": [upload(api)], "client_at": _naive_now()})
    assert r.status_code == 201, r.get_json()
    r = api.post("taixe1", "/api/v1/me/settlement-requests", json={
        "trip_id": t["id"], "expense_ids": [r.get_json()["id"]], "requested_total": 550000,
        "client_at": _naive_now(), "photo_ids": []})
    assert r.status_code == 201, r.get_json()
    # ngày lập phiếu trả về giờ Việt Nam
    assert r.get_json()["created_at"].endswith("+07:00")
    # chuyến khác: báo sự cố khi đang chạy
    t2 = _quick(api, containers=[{"size_type": "20DC"}]).get_json()["trips"][0]
    api.post("taixe1", f"/api/v1/trips/{t2['id']}/accept")
    r = api.post("taixe1", f"/api/v1/me/trips/{t2['id']}/milestone",
                 json={"leg_id": t2["legs"][0]["id"], "action": "ARRIVE", **FIX, "client_at": _naive_now()})
    assert r.status_code == 200, r.get_json()
    r = api.post("taixe1", f"/api/v1/me/trips/{t2['id']}/incident",
                 json={"kind": "BREAKDOWN", "note": "Xì lốp", "lat": FIX["lat"], "lng": FIX["lng"],
                       "client_at": _naive_now(), "photo_ids": []})
    assert r.status_code in (200, 201), r.get_json()
    # còn chuyến đang chạy thì chưa kết thúc ca được (báo rõ chuyến nào)
    r = api.post("taixe1", "/api/v1/me/shift/check-out", json={**BAIXE, "odo": 12345}, idem="co-1")
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "TRIP_RUNNING"


def test_task_times_are_local(api):
    r = api.post("dieudo", "/api/v1/tasks", json={"title": "Gọi khách", "due_at": "2026-12-03T02:00:00Z"})
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["due_at"].startswith("2026-12-03T09:00:00+07:00")
