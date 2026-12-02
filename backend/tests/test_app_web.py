"""App di động: menu giống web, mở trang web trong app bằng vé dùng một lần, danh mục khai báo động."""


def test_menu_matches_web_permissions(api):
    admin = {i["key"] for i in api.get("admin", "/api/v1/me/menu").get_json()["items"]}
    assert {"dashboard", "trips", "users", "res_index", "hr_employees"} <= admin
    dd = api.get("dieudo", "/api/v1/me/menu").get_json()["items"]
    keys = {i["key"] for i in dd}
    assert "orders" in keys and "users" not in keys
    assert all(i["path"].startswith("/admin") and i["section"] for i in dd)
    assert api.get("taixe1", "/api/v1/me/menu").get_json()["items"] == []


def test_web_ticket_opens_logged_in_page(api, client):
    r = api.post("dieudo", "/api/v1/auth/web-ticket", json={"next": "/admin/orders"})
    url = r.get_json()["url"]
    assert url.startswith("/admin/sso?")
    r = client.get(url)
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin/orders")
    page = client.get("/admin/orders")
    assert page.status_code == 200 and 'class="app side-' in page.get_data(as_text=True)
    # vé sai chữ ký bị từ chối; vé của tài xế không được cấp
    assert client.get("/admin/sso?t=xyz").status_code == 400
    assert api.post("taixe1", "/api/v1/auth/web-ticket", json={}).status_code == 403


def test_web_ticket_dies_with_app_session(api, client):
    url = api.post("dieudo", "/api/v1/auth/web-ticket", json={"next": "https://evil.example/x"}).get_json()["url"]
    assert "evil" not in url
    api.post("dieudo", "/api/v1/auth/logout")
    r = client.get(url)
    assert r.status_code == 302 and "/admin/login" in r.headers["Location"]


def test_resource_meta_for_mobile_forms(api):
    names = {i["name"] for i in api.get("admin", "/api/v1/res").get_json()["items"]}
    assert {"customers", "locations", "employees"} <= names
    m = api.get("admin", "/api/v1/res/locations/meta").get_json()
    area = next(f for f in m["fields"] if f["name"] == "area_id")
    assert m["can_edit"] and isinstance(area["options"], list)
    assert api.get("taixe1", "/api/v1/res/employees/meta").status_code == 403
