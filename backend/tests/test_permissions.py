"""Phân quyền vai trò: admin cao nhất (cố định), công ty tự thêm / bớt quyền cho các vai trò khác."""

import re

from .test_admin_web import _web_login


def _csrf(page):
    return re.search(rb'name="_csrf" value="([^"]+)"', page.data).group(1).decode()


def test_admin_pages_all_open(app, seeded):
    c = app.test_client()
    _web_login(c, "admin")
    from tms.admin.support import MENU_GROUPS

    for _title, _icon, items in MENU_GROUPS:
        for label, ep, _perms in items:
            with app.test_request_context():
                from flask import url_for

                url = url_for(ep)
            r = c.get(url)
            assert r.status_code in (200, 302), (label, url, r.status_code)
            if r.status_code == 302:
                assert "/login" not in r.headers["Location"], (label, url)


def test_role_permission_matrix(app, api):
    c = app.test_client()
    _web_login(c, "admin")
    page = c.get("/admin/permissions")
    assert page.status_code == 200 and "Phân quyền vai trò".encode() in page.data
    # kế toán mặc định không tạo lệnh điều độ
    assert api.get("ketoan", "/api/v1/dispatch/options").status_code == 403
    me = set(api.get("ketoan", "/api/v1/auth/me").get_json()["permissions"])
    keep = [f"ACCOUNTANT|{p}" for p in me if p != "settlement.manage"]
    # thêm "dispatch.manage", bỏ "settlement.manage" cho kế toán; cố tình gửi quyền cho Quản trị / Tài xế (bị bỏ qua)
    data = [("_csrf", _csrf(page))] + [("p", k) for k in keep + ["ACCOUNTANT|dispatch.manage", "DRIVER|user.manage",
                                                                    "ACCOUNTANT|attendance.own"]]
    for line in page.data.decode().splitlines():
        for m in re.finditer(r'name="p" value="((?!ACCOUNTANT)[A-Z_]+\|[a-z_.]+)" checked', line):
            data.append(("p", m.group(1)))
    from werkzeug.datastructures import MultiDict

    r = c.post("/admin/permissions", data=MultiDict(data))
    assert r.status_code == 302
    me2 = set(api.get("ketoan", "/api/v1/auth/me").get_json()["permissions"])
    assert "dispatch.manage" in me2 and "settlement.manage" not in me2 and "attendance.own" not in me2
    assert api.get("ketoan", "/api/v1/dispatch/options").status_code == 200
    assert "user.manage" not in api.get("taixe1", "/api/v1/auth/me").get_json()["permissions"]
    # các vai trò khác giữ nguyên
    assert "dispatch.manage" in api.get("dieudo", "/api/v1/auth/me").get_json()["permissions"]
    # admin vẫn đủ quyền; người không có quyền quản lý tài khoản không vào được
    assert len(api.get("admin", "/api/v1/auth/me").get_json()["permissions"]) >= 40
    c2 = app.test_client()
    _web_login(c2, "ketoan")
    assert c2.get("/admin/permissions").status_code == 403
    # khôi phục mặc định
    page = c.get("/admin/permissions")
    c.post("/admin/permissions", data={"_csrf": _csrf(page), "action": "reset"})
    assert api.get("ketoan", "/api/v1/dispatch/options").status_code == 403
