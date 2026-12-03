"""Giao theo chuyến (mặc định): không bắt buộc check-in ca; xe mặc định, vị trí, ngày công theo chuyến."""

from datetime import date

from .test_dispatch_profit import _quick
from .test_v2_flow import cont_no


def test_trip_mode_without_shift(app, api):
    assert api.get("taixe1", "/api/v1/auth/me").get_json()["dispatch_mode"] == "TRIP"
    av = api.get("dieudo", "/api/v1/availability").get_json()
    assert av["mode"] == "TRIP"
    d1 = next(x for x in av["items"] if x["driver_id"] == 1)
    assert d1["on_shift"] is False and "Chưa check-in ca" not in d1["problems"]
    # tài xế chưa check-in ca vẫn được giao lệnh, nhận lệnh và báo mốc
    r = _quick(api, containers=[{"size_type": "40HC", "container_no": cont_no(), "weight_kg": 22000}])
    assert r.status_code == 201 and r.get_json()["assigned"] and not r.get_json()["problems"], r.get_json()
    trip = r.get_json()["trips"][0]
    assert trip["driver_id"] == 1
    assert api.get("taixe1", "/api/v1/me/summary").get_json()["shift"] is None
    assert api.post("taixe1", f"/api/v1/trips/{trip['id']}/accept").status_code == 200
    # vị trí được thu theo lệnh dù không có ca
    r = api.post("taixe1", "/api/v1/me/locations", json={"points": [{"lat": 10.81, "lng": 106.76}]})
    assert r.status_code == 200 and r.get_json()["saved"] == 1, r.get_json()
    live = api.get("dieudo", "/api/v1/tracking/live").get_json()["items"]
    assert any(x["driver_id"] == 1 and x["trip"]["id"] == trip["id"] for x in live)
    # chạy hết các chặng
    for lg in trip["legs"]:
        r = api.post("taixe1", f"/api/v1/me/trips/{trip['id']}/milestone",
                     json={"leg_id": lg["id"], "action": "DONE", "photo_ids": [_up(api)]})
        assert r.status_code == 200, r.get_json()
    assert r.get_json()["status"] == "COMPLETED"
    # ngày có chuyến được tính công khi không có ca
    with app.app_context():
        from sqlalchemy import select

        from tms.extensions import db
        from tms.models import Driver, PayrollPeriod
        from tms.services import payroll_v2

        today = date.today()
        period = PayrollPeriod(start_date=today.replace(day=1),
                               end_date=date(today.year + (today.month == 12), today.month % 12 + 1, 1))
        drv = db.session.scalar(select(Driver).where(Driver.id == 1))
        lines, summary, _w = payroll_v2.compute(period, drv)
        assert summary["worked_days"] >= 1


def _up(api):
    from .test_v2_flow import upload

    return upload(api)


def test_shift_mode_still_blocks(api):
    api.patch("ketoan", "/api/v1/settings", json={"dispatch.mode": "SHIFT"})
    assert api.get("taixe1", "/api/v1/auth/me").get_json()["dispatch_mode"] == "SHIFT"
    r = _quick(api)
    assert r.status_code == 201 and r.get_json()["problems"] and not r.get_json()["assigned"]


def test_equipment_shows_unfinished_trip(api, app):
    """Danh sách xe / romooc khi điều lệnh: ghi rõ xe đang trong lệnh chưa xong, xe rảnh xếp trước."""
    r = _quick(api)
    t = r.get_json()["trips"][0]
    opts = api.get("dieudo", "/api/v1/dispatch/options").get_json()
    veh = {v["id"]: v for v in opts["vehicles"]}
    used = veh[t["vehicle_id"]]
    assert used["busy"] and t["code"] in used["note"] and "đang lệnh" in used["label"]
    assert opts["vehicles"][0]["busy"] is False  # xe rảnh lên đầu
    from .test_admin_web import _web_login

    c = app.test_client()
    _web_login(c, "dieudo")
    html = c.get("/admin/dispatch/new").data.decode()
    assert f"đang lệnh {t['code']}" in html
    # trang chính chuyến đó: không tự báo bận với chính nó
    html = c.get(f"/admin/trips/{t['id']}").data.decode()
    assert f"đang lệnh {t['code']}" not in html
