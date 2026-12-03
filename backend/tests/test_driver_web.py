"""Cổng tài xế trên web: đăng nhập, dùng API qua vé phiên web, không vào được trang quản trị."""

import re

from tms.extensions import db
from tms.services import settings_service


def _login(client, username):
    r = client.get("/admin/login")
    csrf = re.search(rb'name="_csrf" value="([^"]+)"', r.data).group(1).decode()
    r = client.post("/admin/login", data={"_csrf": csrf, "username": username, "password": "Demo@123"})
    return r, csrf


def test_driver_web_portal(app, seeded):
    client = app.test_client()
    r, csrf = _login(client, "taixe1")
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin/driver")
    page = client.get("/admin/driver")
    assert page.status_code == 200 and "Cổng tài xế".encode() in page.data
    csrf = re.search(rb'data-csrf="([^"]+)"', page.data).group(1).decode()
    # trang quản trị khác chuyển về cổng tài xế
    for url in ("/admin/", "/admin/trips", "/admin/expenses", "/admin/settings"):
        r = client.get(url)
        assert r.status_code == 302 and r.headers["Location"].endswith("/admin/driver"), url
    assert client.get("/admin/notifications").status_code == 200
    # vé API gắn phiên web, dùng được các API của app tài xế
    assert client.post("/admin/driver/token").status_code == 400  # thiếu CSRF
    tr = client.post("/admin/driver/token", headers={"X-CSRF-Token": csrf})
    assert tr.status_code == 200, (tr.status_code, tr.data[:300])
    tok = tr.get_json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    s = client.get("/api/v1/me/summary", headers=h)
    assert s.status_code == 200 and s.get_json()["driver"]["code"]
    assert client.get("/api/v1/me/shift/options", headers=h).status_code == 200
    assert client.get("/api/v1/expenses", headers=h).status_code == 200
    # đăng xuất web: vé hết hiệu lực
    client.post("/admin/logout", data={"_csrf": csrf})
    assert client.get("/api/v1/me/summary", headers=h).status_code == 401


def test_driver_web_can_be_turned_off(app, seeded):
    client = app.test_client()
    with app.app_context():
        settings_service.set_value("driver.web_login", False)
        db.session.commit()
    try:
        r, _ = _login(client, "taixe1")
        assert r.status_code == 200 and "ứng dụng di động".encode() in r.data
    finally:
        with app.app_context():
            settings_service.set_value("driver.web_login", True)
            db.session.commit()
    # nhân viên không có cổng tài xế
    _login(client, "ketoan")
    assert client.get("/admin/driver").status_code == 403


def test_update_user_keeps_existing_team(app, seeded):
    """Sửa người dùng: giữ đội cũ + thêm đội mới không lỗi trùng khóa (user_id, team_id)."""
    from sqlalchemy import select

    from tms.models import Team, User
    from tms.services import user_service

    with app.app_context():
        u = db.session.scalar(select(User).where(User.username == "quanly"))
        old = [s.team_id for s in u.scopes]
        assert old
        new_team = Team(code="T-WEB", name="Đội thử")
        db.session.add(new_team)
        db.session.commit()
        user_service.update_user(u.id, u.full_name, u.role, old + [new_team.id])
        assert sorted(s.team_id for s in u.scopes) == sorted(old + [new_team.id])
        user_service.update_user(u.id, u.full_name, u.role, [new_team.id])
        assert [s.team_id for s in u.scopes] == [new_team.id]
        user_service.update_user(u.id, u.full_name, u.role, old)
