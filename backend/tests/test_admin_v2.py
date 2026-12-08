"""Web Admin v0.2: mọi trang render theo vai trò; thao tác web chính (duyệt chuyến, cấu hình, danh mục)."""

import re

import pytest

from tms.services.resources import RESOURCES

from .test_admin_web import _csrf, _web_login
from .test_v2_flow import make_export, run_trip, shift_in

PAGES = ["/admin/orders", "/admin/trips", "/admin/shifts", "/admin/tracking", "/admin/tracking.json", "/admin/duty",
         "/admin/leaves", "/admin/advances", "/admin/expenses", "/admin/ledger", "/admin/pay-items",
         "/admin/reports2", "/admin/reports2?kind=performance", "/admin/reports2?kind=customer&customer_id=1",
         "/admin/reports2?kind=ledger", "/admin/reports2?kind=margin&export=xlsx", "/admin/settings",
         "/admin/notifications", "/admin/r"] + [f"/admin/r/{n}" for n in RESOURCES]


@pytest.fixture
def trip_done(api):
    oid = make_export(api)
    trip = api.post("dieudo", f"/api/v1/orders/{oid}/trips", json={}).get_json()["items"][0]
    shift_in(api)
    api.post("dieudo", f"/api/v1/trips/{trip['id']}/assign", json={"driver_id": 1})
    run_trip(api, trip)
    api.post("taixe1", "/api/v1/advances", json={"amount": 500000, "reason": "x"})
    return oid, trip


@pytest.mark.parametrize("username", ["admin", "ketoan", "chotky", "quanly", "dieudo", "truongca", "thuquy"])
def test_v2_pages_render(app, api, trip_done, username):
    oid, trip = trip_done
    client = app.test_client()
    _web_login(client, username)
    menu_html = client.get("/admin/").data.decode()
    for url in PAGES:
        r = client.get(url)
        assert r.status_code in (200, 403), (username, url, r.status_code, r.data[:300])
        if r.status_code == 403 and "?" not in url and url.count("/") == 2:
            assert f'href="{url}"' not in menu_html
    for url in (f"/admin/orders/{oid}", f"/admin/trips/{trip['id']}", "/admin/ledger/1"):
        assert client.get(url).status_code in (200, 302, 403), (username, url)


def test_web_approve_trip_and_photo(app, api, trip_done):
    _, trip = trip_done
    client = app.test_client()
    _web_login(client, "truongca")
    page = client.get(f"/admin/trips/{trip['id']}").data.decode()
    assert "Duyệt chuyến" in page and "800.000" in page
    img = re.search(r'src="(/admin/attachments/\d+)"', page).group(1)
    assert client.get(img).status_code == 200
    token = _csrf(client, f"/admin/trips/{trip['id']}")
    ver = re.search(r'name="version" value="(\d+)"', page).group(1)
    r = client.post(f"/admin/trips/{trip['id']}", data={"_csrf": token, "action": "approve", "version": ver})
    assert r.status_code == 302
    assert api.get("truongca", f"/api/v1/trips/{trip['id']}").get_json()["status"] == "APPROVED"


def test_web_settings_and_resource(app, api):
    client = app.test_client()
    _web_login(client, "ketoan")
    token = _csrf(client, "/admin/settings")
    r = client.post("/admin/settings", data={"_csrf": token, "pay.scope": "LEG", "payroll.default_mode": "QTY"})
    assert r.status_code == 302
    assert any(i["key"] == "pay.scope" and i["value"] == "LEG"
               for i in api.get("ketoan", "/api/v1/settings").get_json()["items"])
    token = _csrf(client, "/admin/r/customers")
    r = client.post("/admin/r/customers", data={"_csrf": token, "code": "web1", "name": "Khách web", "active": "on"})
    assert r.status_code == 302
    assert "WEB1" in client.get("/admin/r/customers").data.decode()


def test_dispatch_mode_switch_in_settings(app, api):
    client = app.test_client()
    _web_login(client, "admin")
    page = client.get("/admin/settings").data.decode()
    assert "Cách giao việc cho tài xế" in page and 'value="TRIP" checked' in page
    token = _csrf(client, "/admin/settings")
    r = client.post("/admin/settings", data={"_csrf": token, "dispatch.mode": "SHIFT",
                                              "dispatch.require_open_shift": ["off", "on"],
                                              "dispatch.require_shift_to_accept": ["off", "on"]})
    assert r.status_code == 302
    items = {i["key"]: i["value"] for i in api.get("admin", "/api/v1/settings").get_json()["items"]}
    assert items["dispatch.mode"] == "SHIFT"
    assert "Đang giao theo ca" in client.get("/admin/trips").data.decode()


def test_duty_shift_configurable(app, api):
    client = app.test_client()
    _web_login(client, "admin")
    home = client.get("/admin/trips").get_data(as_text=True)
    assert "Ca trực điều độ" not in home  # mặc định điều độ không làm theo ca trực
    assert "Ca tài xế (vào ca)" not in home  # giao theo chuyến: không có ca tài xế
    assert "không dùng ca trực" in client.get("/admin/duty").get_data(as_text=True)
    token = _csrf(client, "/admin/settings")
    client.post("/admin/settings", data={"_csrf": token, "dispatch.mode": "SHIFT",
                                         "dispatch.duty_enabled": ["off", "on"]})
    page = client.get("/admin/trips").get_data(as_text=True)
    assert "Ca trực điều độ" in page and "Ca tài xế (vào ca)" in page
    assert "Mở ca trực" in client.get("/admin/duty").get_data(as_text=True)
    client.post("/admin/settings", data={"_csrf": token, "dispatch.mode": "TRIP", "dispatch.duty_enabled": "off"})
