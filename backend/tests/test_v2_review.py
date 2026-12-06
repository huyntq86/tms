"""Rà soát check-in/out và luồng điều độ ↔ tài xế (bản 0.3)."""

import uuid
from datetime import timedelta

from tms.common.timeutil import utcnow

from .test_v2_flow import BAIXE, make_export, run_trip, shift_in


def new_trip(api):
    oid = make_export(api)
    return api.post("dieudo", f"/api/v1/orders/{oid}/trips", json={}).get_json()["items"][0]


def test_vehicle_cannot_be_shared_between_open_shifts(api):
    assert shift_in(api).status_code == 201
    r = shift_in(api, user="taixe2", vehicle=1, trailer_id=None)
    assert r.status_code == 409 and "đang trong ca" in r.get_json()["error"]["message"]


def test_checkin_review_reasons(api):
    assert shift_in(api, odo=1000).status_code == 201
    api.post("taixe1", "/api/v1/me/shift/check-out", json={**BAIXE, "odo": 1200})
    s = shift_in(api, odo=900, accuracy_m=500).get_json()
    assert "nhỏ hơn km xe" in s["review_reason"] and "sai số lớn" in s["review_reason"]


def test_checkout_releases_unstarted_trips(api):
    t = new_trip(api)
    shift_in(api)
    api.post("dieudo", f"/api/v1/trips/{t['id']}/assign", json={"driver_id": 1})
    api.post("taixe1", f"/api/v1/trips/{t['id']}/accept")
    r = api.post("taixe1", "/api/v1/me/shift/check-out", json={**BAIXE, "odo": 1000})
    assert r.status_code == 200 and "Trả lại lệnh" in (r.get_json()["note"] or "")
    assert api.get("dieudo", f"/api/v1/trips/{t['id']}").get_json()["status"] == "PLANNED"
    notes = api.get("dieudo", "/api/v1/me/notifications").get_json()["items"]
    assert any(n["kind"] == "trip.released" for n in notes)


def test_accept_requires_open_shift(api):
    api.patch("ketoan", "/api/v1/settings", json={"dispatch.mode": "SHIFT"})
    t = new_trip(api)
    r = api.post("truongca", f"/api/v1/trips/{t['id']}/assign", json={"driver_id": 1, "force": True})
    assert r.status_code == 200
    r = api.post("taixe1", f"/api/v1/trips/{t['id']}/accept")
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "NO_OPEN_SHIFT"


def test_max_active_trips(api):
    api.patch("ketoan", "/api/v1/settings", json={"dispatch.max_active_trips": 1})
    t1, t2 = new_trip(api), new_trip(api)
    shift_in(api)
    assert api.post("dieudo", f"/api/v1/trips/{t1['id']}/assign", json={"driver_id": 1}).status_code == 200
    r = api.post("dieudo", f"/api/v1/trips/{t2['id']}/assign", json={"driver_id": 1})
    assert r.status_code == 409 and "lệnh chưa xong" in r.get_json()["error"]["message"]


def test_staff_milestone_needs_reason_and_off_site_flag(api):
    t = new_trip(api)
    shift_in(api)
    api.post("dieudo", f"/api/v1/trips/{t['id']}/assign", json={"driver_id": 1})
    api.post("taixe1", f"/api/v1/trips/{t['id']}/accept")
    leg = t["legs"][0]
    r = api.post("dieudo", f"/api/v1/me/trips/{t['id']}/milestone", json={"leg_id": leg["id"], "action": "ARRIVE"})
    assert r.status_code == 422
    # tài xế báo đến khi đang cách ICD xa (ở bãi xe công ty)
    r = api.post("taixe1", f"/api/v1/me/trips/{t['id']}/milestone",
                 json={"leg_id": leg["id"], "action": "ARRIVE", **{k: BAIXE[k] for k in ("lat", "lng")}})
    assert r.status_code == 200
    ev = [e for e in api.get("truongca", f"/api/v1/trips/{t['id']}").get_json()["events"] if e["type"] == "ARRIVE"]
    assert ev and ev[0]["data"]["off_site_m"] > 1000


def test_force_close_uses_last_activity_and_blocks_running(api):
    t = new_trip(api)
    s = shift_in(api).get_json()
    api.post("dieudo", f"/api/v1/trips/{t['id']}/assign", json={"driver_id": 1})
    api.post("taixe1", f"/api/v1/trips/{t['id']}/accept")
    api.post("taixe1", f"/api/v1/me/trips/{t['id']}/milestone", json={"leg_id": t["legs"][0]["id"], "action": "ARRIVE"})
    r = api.post("truongca", f"/api/v1/shifts/{s['id']}/force-close", json={"note": "quên"})
    assert r.status_code == 409
    api.post("truongca", f"/api/v1/trips/{t['id']}/cancel", json={"reason": "khách hủy"})
    r = api.post("truongca", f"/api/v1/shifts/{s['id']}/force-close", json={"note": "quên check-out"})
    assert r.status_code == 200 and r.get_json()["status"] == "NEEDS_REVIEW"


def test_plan_alerts_and_auto_unassign(api, app):
    t = new_trip(api)
    soon = (utcnow() + timedelta(hours=1)).isoformat()
    assert api.patch("dieudo", f"/api/v1/trips/{t['id']}", json={"planned_start": soon}).status_code == 200
    t2 = new_trip(api)
    shift_in(api)
    api.post("dieudo", f"/api/v1/trips/{t2['id']}/assign", json={"driver_id": 1})
    api.patch("ketoan", "/api/v1/settings", json={"dispatch.auto_unassign_min": 1})
    with app.app_context():
        from tms.extensions import db
        from tms.models import Trip
        from tms.services import alerts_service

        db.session.get(Trip, t2["id"]).assigned_at = utcnow() - timedelta(minutes=5)
        db.session.commit()
        alerts_service.run_all()
    notes = api.get("dieudo", "/api/v1/me/notifications").get_json()["items"]
    kinds = {n["kind"] for n in notes}
    assert "trip.unassigned_soon" in kinds and "trip.auto_unassigned" in kinds
    assert api.get("dieudo", f"/api/v1/trips/{t2['id']}").get_json()["status"] == "PLANNED"


_ = (uuid, run_trip)


def test_dispatcher_without_team_sees_whole_company(api, app):
    """Công ty không chia đội: điều độ chưa được giao đội vẫn thấy ca / chấm công của mọi tài xế."""
    with app.app_context():
        from sqlalchemy import delete

        from tms.extensions import db
        from tms.models import ManagerScope, User

        uid = db.session.query(User.id).filter_by(username="dieudo").scalar()
        db.session.execute(delete(ManagerScope).where(ManagerScope.user_id == uid))
        db.session.commit()
    assert shift_in(api).status_code == 201
    items = api.get("dieudo", "/api/v1/shifts").get_json()["items"]
    assert len(items) == 1


def test_shift_lead_confirms_open_checkin_from_notification(api, app, client):
    """Check-in ngoài điểm: trưởng ca mở link thông báo trên web và xác nhận ngay khi ca đang chạy."""
    from .test_admin_web import _csrf, _web_login

    s = shift_in(api, lat=10.0, lng=105.0).get_json()
    notes = api.get("truongca", "/api/v1/me/notifications").get_json()["items"]
    link = next(n["link"] for n in notes if n["kind"] == "shift.review")
    assert link == f"/admin/shifts/{s['id']}"
    # nằm trong danh sách "cần duyệt" dù ca chưa kết thúc
    pending = api.get("truongca", "/api/v1/shifts", query_string={"status": "NEEDS_REVIEW"}).get_json()["items"]
    assert [x["id"] for x in pending] == [s["id"]]
    _web_login(client, "truongca")
    token = _csrf(client, link)
    assert "Xác nhận vào ca" in client.get(link).get_data(as_text=True)
    r = client.post(link, data={"_csrf": token, "shift_id": s["id"], "action": "approve", "note": "ok"},
                    headers={"Referer": link})
    assert r.status_code == 302
    got = api.get("truongca", "/api/v1/shifts").get_json()["items"][0]
    assert got["status"] == "OPEN" and not got["review_reason"]
    # check-out bình thường sau khi đã xác nhận: không phải duyệt lại
    assert api.post("taixe1", "/api/v1/me/shift/check-out", json={**BAIXE, "odo": 1000}).get_json()["status"] == "CLOSED"
