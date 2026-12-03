"""M07: Web Admin - đăng nhập, menu theo quyền, các màn hình chính và luồng duyệt/chốt."""

import re
from datetime import date

import pytest

from .conftest import CATLAI, CONT20


def _web_login(client, username):
    r = client.get("/admin/login")
    token = re.search(rb'name="_csrf" value="([^"]+)"', r.data).group(1).decode()
    r = client.post("/admin/login", data={"_csrf": token, "username": username, "password": "Demo@123"})
    assert r.status_code == 302, r.data[:500]
    return token


def _csrf(client, url):
    r = client.get(url)
    assert r.status_code == 200, (url, r.status_code)
    return re.search(rb'name="_csrf" value="([^"]+)"', r.data).group(1).decode()


PAGES = ["/admin/", "/admin/attendances", "/admin/periods", "/admin/reports", "/admin/drivers", "/admin/vehicles",
         "/admin/catalog", "/admin/pricing", "/admin/imports", "/admin/users", "/admin/audit", "/admin/account/password"]


@pytest.mark.parametrize("username", ["admin", "ketoan", "chotky", "quanly"])
def test_pages_render_by_role(app, seeded, api, on_day, username):
    # có dữ liệu để các trang hiển thị đầy đủ
    on_day(date(2026, 11, 3))
    att = api.checkin().get_json()
    api.add(att["id"], CONT20, CATLAI, 3)
    api.submit(att["id"])
    client = app.test_client()
    _web_login(client, username)
    menu_html = client.get("/admin/").data.decode()
    for url in PAGES:
        r = client.get(url)
        assert r.status_code in (200, 403), (username, url, r.status_code)
        if r.status_code == 403:
            assert f'href="{url}"' not in menu_html  # menu ẩn mục không có quyền
    assert client.get(f"/admin/attendances/{att['id']}").status_code == 200
    assert client.get(f"/admin/periods/{att['period_id']}").status_code == 200


def test_driver_cannot_use_web(app, seeded):
    client = app.test_client()
    r = client.get("/admin/login")
    token = re.search(rb'name="_csrf" value="([^"]+)"', r.data).group(1).decode()
    r = client.post("/admin/login", data={"_csrf": token, "username": "taixe1", "password": "Demo@123"})
    assert r.status_code == 200 and "ứng dụng di động".encode() in r.data


def test_csrf_required(app, seeded):
    client = app.test_client()
    _web_login(client, "ketoan")
    r = client.post("/admin/periods", data={"year": 2026, "month": 12})
    assert r.status_code == 400


def test_web_full_flow(app, seeded, api, on_day):
    on_day(date(2026, 11, 3))
    att = api.checkin().get_json()
    api.add(att["id"], CONT20, CATLAI, 3)
    api.submit(att["id"])
    pid = att["period_id"]

    mgr = app.test_client()
    _web_login(mgr, "quanly")
    tok = _csrf(mgr, f"/admin/attendances/{att['id']}")
    r = mgr.post(f"/admin/attendances/{att['id']}/approve", data={"_csrf": tok}, follow_redirects=True)
    assert "Đã duyệt".encode() in r.data

    acc = app.test_client()
    _web_login(acc, "ketoan")
    tok = _csrf(acc, f"/admin/periods/{pid}")
    r = acc.post(f"/admin/periods/{pid}/calculate", data={"_csrf": tok}, follow_redirects=True)
    assert b"450.000" in r.data

    closer = app.test_client()
    _web_login(closer, "chotky")
    tok = _csrf(closer, f"/admin/periods/{pid}")
    v = api.period_version(pid)
    closer.post(f"/admin/periods/{pid}/approve", data={"_csrf": tok, "version": v})
    r = closer.post(f"/admin/periods/{pid}/close", data={"_csrf": tok, "version": v + 1}, follow_redirects=True)
    assert "Đã chốt kỳ".encode() in r.data
    r = closer.get(f"/admin/periods/{pid}/export")
    assert r.status_code == 200 and r.data[:2] == b"PK"

    # Lỗi nghiệp vụ hiển thị thành thông báo, không 500
    tok = _csrf(acc, "/admin/pricing")
    r = acc.post("/admin/pricing", data={"_csrf": tok, "action": "create", "work_type_id": CONT20, "area_id": CATLAI,
                                         "price": "1", "valid_from": "2026-03-01", "valid_to_incl": "2026-03-31"},
                 follow_redirects=True)
    assert "chồng lấn".encode() in r.data


def test_pricing_end_date_inclusive(client, app, seeded):
    """Nhập "áp dụng đến hết ngày 31/12" → giá còn hiệu lực ngày 31/12, hết từ 01/01; bảng hiện "hết ngày 31/12"."""
    from tms.extensions import db
    from tms.services import catalog_service

    with app.app_context():
        area_id = catalog_service.create_area("KV-TEST-END", "Khu vực thử ngày kết thúc").id
        db.session.commit()
    _web_login(client, "ketoan")
    tok = _csrf(client, "/admin/pricing")
    r = client.post("/admin/pricing", data={"_csrf": tok, "action": "create", "work_type_id": CONT20, "area_id": area_id,
                                            "price": "777000", "valid_from": "2030-01-01", "valid_to_incl": "2030-12-31"},
                    follow_redirects=True)
    html = r.get_data(as_text=True)
    import re as _re

    assert "777.000" in html, _re.findall(r'flash[^>]*>([^<]+)<', html) or html[html.find("<main"):][:1500] and "hết ngày 31/12/2030" in html and "Đơn giá theo loại container" in html
    with app.app_context():
        assert catalog_service.resolve_price(CONT20, area_id, date(2030, 12, 31)).price == 777000
        assert catalog_service.resolve_price(CONT20, area_id, date(2031, 1, 1)) is None
