"""Giao diện theo công ty (tên, logo, màu, kiểu menu), thanh thông báo hệ thống, menu nhóm theo nghiệp vụ."""

import io

from .test_admin_web import _csrf, _web_login

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
       b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82")


def _post(client, data, files=None):
    token = _csrf(client, "/admin/branding")
    body = {"_csrf": token, **data}
    if files:
        body.update(files)
    return client.post("/admin/branding", data=body, headers={"Referer": "/admin/branding"},
                       content_type="multipart/form-data" if files else None)


def test_branding_colors_logo_and_public_api(client, api):
    _web_login(client, "admin")
    r = _post(client, {"action": "brand", "brand.name": "Vận tải ABC", "brand.slogan": "Nhanh – đúng giờ",
                       "brand.primary": "#1D4ED8", "brand.accent": "#c2410c", "brand.sidebar": "brand"})
    assert r.status_code == 302
    html = client.get("/admin/").get_data(as_text=True)
    assert "Vận tải ABC" in html and "--brand:#1d4ed8" in html and "side-brand" in html
    # màu sai bị từ chối
    _post(client, {"action": "brand", "brand.name": "X", "brand.slogan": "", "brand.primary": "blue",
                   "brand.accent": "#c2410c", "brand.sidebar": "dark"})
    assert "--brand:#1d4ed8" in client.get("/admin/").get_data(as_text=True)
    # logo: chỉ nhận ảnh thật
    r = _post(client, {"action": "logo"}, {"logo": (io.BytesIO(b"<svg onload=alert(1)>"), "x.svg")})
    assert client.get("/admin/brand/logo").status_code == 404
    r = _post(client, {"action": "logo"}, {"logo": (io.BytesIO(PNG), "logo.png")})
    assert r.status_code == 302
    lg = client.get("/admin/brand/logo")
    assert lg.status_code == 200 and lg.mimetype == "image/png"
    # API công khai cho app (chưa đăng nhập)
    b = client.get("/api/v1/branding").get_json()
    assert b["name"] == "Vận tải ABC" and b["primary"] == "#1d4ed8" and b["logo_url"].startswith("/admin/brand/logo")
    # trang đăng nhập dùng thương hiệu
    client.post("/admin/logout", data={"_csrf": _csrf(client, "/admin/")})
    login = client.get("/admin/login").get_data(as_text=True)
    assert "Vận tải ABC" in login and "Nhanh – đúng giờ" in login and "/admin/brand/logo" in login
    _web_login(client, "admin")
    _post(client, {"action": "logo_remove"})
    assert client.get("/admin/brand/logo").status_code == 404


def test_system_notice_audience(client, api):
    _web_login(client, "admin")
    _post(client, {"action": "notice", "notice.enabled": "on", "notice.text": "Bảo trì 22h tối nay",
                   "notice.level": "warning", "notice.audience": "drivers", "notice.until": ""})
    b = client.get("/api/v1/branding").get_json()
    assert b["notice"]["drivers"]["text"] == "Bảo trì 22h tối nay" and b["notice"]["staff"] is None
    assert "Bảo trì 22h tối nay" not in client.get("/admin/").get_data(as_text=True)
    _post(client, {"action": "notice", "notice.enabled": "on", "notice.text": "Chốt công trước 17h",
                   "notice.level": "danger", "notice.audience": "all", "notice.until": ""})
    assert "Chốt công trước 17h" in client.get("/admin/").get_data(as_text=True)
    # hết hạn thì tự ẩn
    _post(client, {"action": "notice", "notice.enabled": "on", "notice.text": "Hết hạn rồi",
                   "notice.level": "info", "notice.audience": "all", "notice.until": "2020-01-01T08:00"})
    assert "Hết hạn rồi" not in client.get("/admin/").get_data(as_text=True)
    # người không có quyền cấu hình không vào được
    client.post("/admin/logout", data={"_csrf": _csrf(client, "/admin/")})
    _web_login(client, "dieudo")
    assert client.get("/admin/branding").status_code in (302, 403)


def test_menu_groups(api, client):
    items = api.get("ketoan", "/api/v1/me/menu").get_json()["items"]
    sections = list(dict.fromkeys(i["section"] for i in items))
    assert sections[0] == "Chung" and "Tiền & chi phí" in sections and all(i["icon"] for i in items)
    # nhóm không có chức năng nào thì ẩn
    assert "Điều độ" not in sections
    keys = [i["key"] for i in api.get("admin", "/api/v1/me/menu").get_json()["items"]]
    assert len(keys) == len(set(keys)) and "branding" in keys
    _web_login(client, "dieudo")
    html = client.get("/admin/trips").get_data(as_text=True)
    assert "Bảng điều độ / chuyến</strong>" in html and 'id="navq"' in html  # đường dẫn trên thanh trên cùng
