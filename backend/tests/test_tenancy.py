"""Nhiều công ty: console, định tuyến /t/<MST>, tách database, khóa công ty, cổng đăng nhập theo MST."""

import os
import re

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

A, B, LEG = "0311111111", "0322222222-001", "0399999999"


@pytest.fixture(scope="module")
def mt(app):
    base = os.getenv("TEST_DATABASE_URL", "postgresql+psycopg2://postgres@localhost/tms_test")
    env = {"DATABASE_URL": base, "CONSOLE_DATABASE_URL": make_url(base).set(database="tms_test_console")
           .render_as_string(hide_password=False), "CONSOLE_ADMIN_USER": "console",
           "CONSOLE_ADMIN_PASSWORD": "Console@123", "UPLOAD_DIR": "/tmp/tms-mt-test"}
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    from tms.tenancy import registry, store
    from tms.tenancy.console import bootstrap, create_console_app
    from tms.tenancy.dispatcher import TenantDispatcher

    def cleanup():
        store.reset_engine()
        eng = store.maintenance_engine(base)
        with eng.connect() as c:
            for db_name in ("tms_test_console", registry.db_name_for(A), registry.db_name_for(B)):
                c.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=:n"),
                          {"n": db_name})
                c.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        eng.dispose()

    cleanup()
    bootstrap(lambda *_: None)
    registry.register_existing(LEG, "Công ty gốc", base, actor="test")
    registry.provision(A, "Công ty A", admin_password="Admin@123", actor="test")
    registry.provision(B, "Công ty B", admin_password="Admin@123", actor="test", max_users=2)
    console = create_console_app({"TESTING": True})
    from werkzeug.test import Client
    from werkzeug.wrappers import Response

    disp = TenantDispatcher(console, LEG)

    def local(environ, start_response):  # trình duyệt trong mạng nội bộ
        environ.setdefault("REMOTE_ADDR", "127.0.0.1")
        return disp(environ, start_response)

    client = Client(local, Response, use_cookies=True)
    client.public = Client(TenantDispatcher(create_console_app({"TESTING": True}, console_enabled=False), LEG),
                           Response, use_cookies=True)
    client.only = Client(create_console_app({"TESTING": True}, console_only=True), Response, use_cookies=True)
    yield client, registry, store
    registry._apps.clear()
    cleanup()
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def _login(client, code, user="admin", pw="Admin@123"):
    return client.post(f"/t/{code}/api/v1/auth/login", json={"username": user, "password": pw})


def test_databases_are_isolated(mt):
    client, registry, store = mt
    ra = _login(client, A)
    assert ra.status_code == 200, ra.get_data(as_text=True)
    tok_a = ra.get_json()["access_token"]
    h = {"Authorization": f"Bearer {tok_a}"}
    r = client.post(f"/t/{A}/api/v1/users", json={"username": "chi_a", "password": "Demo@1234", "full_name": "Chỉ ở A",
                                                  "role": "ACCOUNTANT"}, headers=h)
    assert r.status_code == 201, r.get_json()
    names_a = {u["username"] for u in client.get(f"/t/{A}/api/v1/users", headers=h).get_json()["items"]}
    tok_b = _login(client, B).get_json()["access_token"]
    names_b = {u["username"] for u in client.get(f"/t/{B}/api/v1/users",
                                                 headers={"Authorization": f"Bearer {tok_b}"}).get_json()["items"]}
    assert "chi_a" in names_a and "chi_a" not in names_b
    # token của A không dùng được ở B (khóa ký riêng từng công ty)
    assert client.get(f"/t/{B}/api/v1/auth/me", headers=h).status_code == 401
    # tài khoản A không đăng nhập được B
    assert _login(client, B, "chi_a", "Demo@1234").status_code == 401


def test_unknown_suspended_and_lookup(mt):
    client, registry, store = mt
    assert client.get("/t/0300000000/api/v1/auth/me").status_code == 404
    r = client.get(f"/api/v1/tenants/{A}")
    assert r.status_code == 200 and r.get_json()["api_base"] == f"/t/{A}/api/v1"
    registry.set_status(A, "SUSPENDED", "test")
    try:
        assert _login(client, A).status_code == 403
        assert client.get(f"/api/v1/tenants/{A}").status_code == 403
    finally:
        registry.set_status(A, "ACTIVE", "test")
    assert _login(client, A).status_code == 200


def test_user_quota(mt):
    client, registry, store = mt
    h = {"Authorization": "Bearer " + _login(client, B).get_json()["access_token"]}
    body = {"password": "Demo@1234", "full_name": "x", "role": "ACCOUNTANT"}
    r = client.post(f"/t/{B}/api/v1/users", json={"username": "user1", **body}, headers=h)
    assert r.status_code == 201, r.get_json()
    r = client.post(f"/t/{B}/api/v1/users", json={"username": "user2", **body}, headers=h)
    assert r.status_code == 422 and "giới hạn" in r.get_json()["error"]["message"]


def test_web_paths_cookies_and_portal(mt):
    client, registry, store = mt
    r = client.get(f"/go?mst={A}&username=admin")
    assert r.status_code == 302 and r.headers["Location"].startswith(f"/t/{A}/admin/login")
    page = client.get(f"/t/{A}/admin/login").get_data(as_text=True)
    assert "Công ty A" in page and f"/t/{A}/admin" in page
    token = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    r = client.post(f"/t/{A}/admin/login", data={"_csrf": token, "username": "admin", "password": "Admin@123"})
    assert r.status_code == 302 and r.headers["Location"].startswith(f"/t/{A}/admin")
    assert f"Path=/t/{A}" in r.headers.get("Set-Cookie", "")
    assert client.get("/go?mst=123").status_code == 404
    # web cũ không tiền tố -> chuyển sang công ty gốc
    r = client.get("/admin/trips")
    assert r.status_code == 302 and r.headers["Location"] == f"/t/{LEG}/admin/trips"


def test_console_create_tenant_flow(mt):
    client, registry, store = mt
    page = client.get("/console/login").get_data(as_text=True)
    token = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    r = client.post("/console/login", data={"_csrf": token, "username": "console", "password": "Console@123"})
    assert r.status_code == 302
    home = client.get("/console").get_data(as_text=True)
    assert A in home and "Công ty B" in home and LEG in home
    detail = client.get(f"/console/tenants/{A}")
    assert detail.status_code == 200
    token = re.search(r'name="_csrf" value="([^"]+)"', detail.get_data(as_text=True)).group(1)
    r = client.post(f"/console/tenants/{A}", data={"_csrf": token, "action": "reset_admin", "username": "admin"})
    assert r.status_code == 302
    shown = client.get(f"/console/tenants/{A}").get_data(as_text=True)
    pw = re.search(r'class="pw mono">([^<]+)<', shown).group(1)
    assert _login(client, A, "admin", pw).status_code == 200
    # chưa khóa thì không xóa được
    r = client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "drop", "confirm": B})
    assert store.lookup(B) is not None
    assert client.get("/console/audit").status_code == 200


def test_console_private_only(mt):
    client, registry, store = mt
    # tên miền công khai: không có console, vẫn có cổng nhập MST
    assert client.public.get("/console/login").status_code == 404
    assert client.public.get("/").status_code == 200
    # tiến trình console riêng: IP nội bộ vào được, IP công khai thì 404 (kể cả giả X-Forwarded-For)
    assert client.only.get("/console/login", environ_base={"REMOTE_ADDR": "10.1.2.3"}).status_code == 200
    assert client.only.get("/console/login", environ_base={"REMOTE_ADDR": "192.168.1.20"}).status_code == 200
    assert client.only.get("/console/login", environ_base={"REMOTE_ADDR": "113.161.5.9"},
                           headers={"X-Forwarded-For": "10.0.0.1"}).status_code == 404
    r = client.only.get("/", environ_base={"REMOTE_ADDR": "10.1.2.3"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/console")


def test_custom_domain(mt):
    client, registry, store = mt
    registry.set_domain(B, "https://TMS.CongTyA.vn/admin", "test")
    try:
        assert store.lookup(B)["domain"] == "tms.congtya.vn"
        with pytest.raises(registry.ProvisionError):
            registry.set_domain(A, "tms.congtya.vn", "test")
        with pytest.raises(registry.ProvisionError):
            registry.set_domain(A, "không hợp lệ", "test")
        h = {"Host": "tms.congtya.vn"}
        r = client.get("/admin/login", headers=h)
        page = r.get_data(as_text=True)
        assert r.status_code == 200 and "Công ty B" in page and "Đổi công ty" not in page
        assert 'action' not in page or '/t/' not in page
        token = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
        assert "Path=/;" in r.headers.get("Set-Cookie", "") or "Path=/" in r.headers.get("Set-Cookie", "")
        r = client.post("/admin/login", headers=h, data={"_csrf": token, "username": "admin", "password": "Admin@123"})
        assert r.status_code == 302 and r.headers["Location"].startswith("/admin") and "/t/" not in r.headers["Location"]
        assert client.post("/api/v1/auth/login", headers=h,
                           json={"username": "admin", "password": "Admin@123"}).status_code == 200
        # tên miền riêng không mở được console
        assert client.get("/console/login", headers=h).status_code == 404
        # app tài xế dùng tên miền này làm máy chủ: tra MST và API công ty khác vẫn chạy
        assert client.get(f"/api/v1/tenants/{A}", headers=h).get_json()["api_base"] == f"/t/{A}/api/v1"
        assert client.post(f"/t/{A}/api/v1/auth/login", headers=h,
                           json={"username": "x", "password": "y"}).status_code == 401
        # đường dẫn cũ trên tên miền chung: web chuyển sang tên miền riêng, API vẫn chạy cho app tài xế
        r = client.get(f"/t/{B}/admin/login?x=1")
        assert r.status_code == 302 and r.headers["Location"] == "http://tms.congtya.vn/admin/login?x=1"
        assert _login(client, B).status_code == 200
    finally:
        registry.set_domain(B, "", "test")
    assert client.get(f"/t/{B}/admin/login").status_code == 200


def test_domain_agent_queue(mt):
    client, registry, store = mt
    from tms.tenancy.console import agent_token

    h = {"Authorization": f"Bearer {agent_token()}"}
    assert client.get("/console/agent/jobs").status_code == 404  # thiếu khóa
    registry.set_domain(A, "tms.khachhang-a.vn", "test")
    jobs = client.get("/console/agent/jobs", headers=h).get_json()["jobs"]
    j = next(x for x in jobs if x["domain"] == "tms.khachhang-a.vn")
    assert j["action"] == "add"
    # DNS chưa trỏ -> chờ, không lấy lại ngay
    client.post(f"/console/agent/jobs/{j['id']}", headers=h, json={"result": "wait_dns", "note": "chưa có bản ghi A"})
    assert all(x["domain"] != "tms.khachhang-a.vn" for x in client.get("/console/agent/jobs", headers=h).get_json()["jobs"])
    assert registry.domain_job("tms.khachhang-a.vn").status == "WAIT_DNS"
    # đổi sang tên miền khác: tên cũ phải gỡ, tên mới thêm
    registry.set_domain(A, "tms2.khachhang-a.vn", "test")
    jobs = {x["domain"]: x for x in client.get("/console/agent/jobs", headers=h).get_json()["jobs"]}
    assert jobs["tms.khachhang-a.vn"]["action"] == "remove" and jobs["tms2.khachhang-a.vn"]["action"] == "add"
    client.post(f"/console/agent/jobs/{jobs['tms.khachhang-a.vn']['id']}", headers=h, json={"result": "removed"})
    client.post(f"/console/agent/jobs/{jobs['tms2.khachhang-a.vn']['id']}", headers=h, json={"result": "ok"})
    assert registry.domain_job("tms.khachhang-a.vn") is None
    assert registry.domain_job("tms2.khachhang-a.vn").status == "ACTIVE"
    registry.set_domain(A, "", "test")
    assert registry.domain_job("tms2.khachhang-a.vn").present is False


def test_reset_admin_unlocks(mt):
    client, registry, store = mt
    for _ in range(6):
        _login(client, B, "admin", "sai-mat-khau-1")
    assert _login(client, B, "admin", "Admin@123").status_code == 401  # đang bị khóa tạm
    pw = registry.reset_admin_password(B, "ADMIN", "test")
    assert _login(client, B, "admin", pw).status_code == 200


def test_login_bound_to_tax_code(mt):
    client, registry, store = mt
    ok = client.post(f"/t/{B}/api/v1/auth/login", json={"username": "admin", "password": "Admin@123", "tax_code": B})
    if ok.status_code != 200:  # mật khẩu B có thể đã đặt lại ở test trước
        pw = registry.reset_admin_password(B, "admin", "test")
        ok = client.post(f"/t/{B}/api/v1/auth/login", json={"username": "admin", "password": pw, "tax_code": B})
    assert ok.status_code == 200
    me = ok.get_json()["user"]
    assert me["tenant"]["tax_code"] == B and "user.manage" in me["permissions"] and me["role_label"]
    # MST khác với công ty của đường dẫn -> từ chối, kể cả đúng mật khẩu
    r = client.post(f"/t/{B}/api/v1/auth/login", json={"username": "admin", "password": "x", "tax_code": A})
    assert r.status_code == 401 and r.get_json()["error"]["code"] == "TENANT_MISMATCH"


def _console(client):
    page = client.get("/console/login").get_data(as_text=True)
    token = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    client.post("/console/login", data={"_csrf": token, "username": "console", "password": "Console@123"})
    page = client.get(f"/console/tenants/{B}").get_data(as_text=True)
    return re.search(r'name="_csrf" value="([^"]+)"', page).group(1)


def test_console_modules_per_tenant(mt):
    client, registry, store = mt
    token = _console(client)
    pw = registry.reset_admin_password(B, "admin", "test")
    # module tùy chọn (Kinh doanh – báo giá) mặc định tắt: cổng khách không mở, menu không có
    assert client.get(f"/t/{B}/bao-gia").status_code == 404
    tok0 = _login(client, B, "admin", pw).get_json()["access_token"]
    me0 = client.get(f"/t/{B}/api/v1/auth/me", headers={"Authorization": f"Bearer {tok0}"}).get_json()
    assert "quote" in me0["modules_off"] and "dispatch" not in me0["modules_off"]
    from tms.modules import MODULES

    client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "modules", "module": list(MODULES)})
    assert client.get(f"/t/{B}/bao-gia").status_code == 200
    assert client.get(f"/t/{A}/bao-gia").status_code == 404  # công ty khác không bị ảnh hưởng
    # tắt điều độ, tài chính và app di động cho công ty B; A không bị ảnh hưởng
    keep = ["tracking", "attendance", "payroll", "reports", "hr", "plan", "mobile"]
    r = client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "modules", "module": keep,
                                                     "backup_auto": "1"})
    assert r.status_code == 302
    lr = _login(client, B, "admin", pw)
    assert lr.status_code == 200, lr.get_json()
    tok = lr.get_json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    me = client.get(f"/t/{B}/api/v1/auth/me", headers=h).get_json()
    assert set(me["modules_off"]) == {"dispatch", "finance", "quote"}
    r = client.get(f"/t/{B}/api/v1/trips", headers=h)
    assert r.status_code == 403 and r.get_json()["error"]["code"] == "MODULE_DISABLED"
    assert client.get(f"/t/{B}/api/v1/advances", headers=h).status_code == 403
    assert client.get(f"/t/{B}/api/v1/auth/me", headers=h).status_code == 200
    keys = {i["key"] for i in client.get(f"/t/{B}/api/v1/me/menu", headers=h).get_json()["items"]}
    assert "trips" not in keys and "expenses" not in keys and "users" in keys
    tok_a = _login(client, A, "admin", "Admin@123").get_json().get("access_token")
    if tok_a:  # A vẫn đủ module
        assert client.get(f"/t/{A}/api/v1/trips", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 200
    # tắt app di động: API (trừ trang công khai) bị chặn
    keep.remove("mobile")
    client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "modules", "module": keep})
    r = _login(client, B, "admin", pw)
    assert r.status_code == 403 and r.get_json()["error"]["code"] == "MODULE_DISABLED"
    assert client.get(f"/t/{B}/api/v1/branding").status_code == 200
    # bật lại tất cả
    client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "modules",
                                                "module": keep + ["mobile", "dispatch", "finance"], "backup_auto": "1"})
    assert _login(client, B, "admin", pw).status_code == 200


def test_console_backup_restore(mt, tmp_path, monkeypatch):
    client, registry, store = mt
    monkeypatch.setenv("TENANT_BACKUP_DIR", str(tmp_path))
    token = _console(client)
    pw = registry.reset_admin_password(B, "admin", "test")
    from tms.tenancy import backup

    tok = _login(client, B, "admin", pw).get_json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    me = client.get(f"/t/{B}/api/v1/auth/me", headers=h).get_json()
    uid = me["id"]
    assert client.patch(f"/t/{B}/api/v1/users/{uid}", headers=h, json={"full_name": "Trước sao lưu"}).status_code == 200
    r = client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "backup"})
    assert r.status_code == 302
    bs = backup.list_backups(B)
    assert len(bs) == 1 and bs[0]["kind"] == "manual" and bs[0]["size"] > 1000
    name = bs[0]["name"]
    page = client.get(f"/console/tenants/{B}").get_data(as_text=True)
    assert name in page and "Module chức năng" in page
    dl = client.get(f"/console/tenants/{B}/backups/{name}")
    assert dl.status_code == 200 and dl.data[:2] == b"\x1f\x8b"
    assert client.get(f"/console/tenants/{B}/backups/..%2F..%2Fetc%2Fpasswd").status_code == 404
    assert client.get(f"/console/tenants/{A}/backups/{name}").status_code == 404  # tệp của công ty khác
    # dữ liệu thay đổi sau sao lưu
    client.patch(f"/t/{B}/api/v1/users/{uid}", headers=h, json={"full_name": "Đã sửa sau sao lưu"})
    # khôi phục: phải gõ đúng MST
    client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "restore", "name": name, "confirm": "x"})
    assert len(backup.list_backups(B)) == 1
    r = client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "restore", "name": name, "confirm": B})
    assert r.status_code == 302
    page = client.get(f"/console/tenants/{B}").get_data(as_text=True)
    flashes = re.findall(r'class="flash (\w+)">([^<]+)<', page)
    assert any(k == "success" and "Đã khôi phục" in m for k, m in flashes), flashes
    kinds = sorted(b["kind"] for b in backup.list_backups(B))
    assert kinds == ["manual", "prerestore"]
    tok = _login(client, B, "admin", pw).get_json()["access_token"]
    me = client.get(f"/t/{B}/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).get_json()
    assert me["full_name"] == "Trước sao lưu"
    # sao lưu tự động hằng ngày: một bản / ngày
    assert B in backup.run_due(lambda *_: None, hour=0)
    assert B not in backup.run_due(lambda *_: None, hour=0)
    # xóa bản sao lưu
    client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "backup_delete", "name": name})
    assert name not in [b["name"] for b in backup.list_backups(B)]


def test_web_hides_disabled_modules(mt):
    client, registry, store = mt
    token = _console(client)
    pw = registry.reset_admin_password(B, "admin", "test")
    keep = ["dispatch", "tracking", "attendance", "finance", "reports", "plan", "mobile"]  # tắt lương + nhân sự
    client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "modules", "module": keep, "backup_auto": "1"})
    page = client.get(f"/t/{B}/admin/login").get_data(as_text=True)
    tok = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    r = client.post(f"/t/{B}/admin/login", data={"_csrf": tok, "username": "admin", "password": pw})
    assert r.status_code in (302, 303)
    home = client.get(f"/t/{B}/admin/").get_data(as_text=True)
    assert "Phiếu lương của tôi" not in home and "Kỳ lương" not in home and "/hr/employees" not in home
    settings = client.get(f"/t/{B}/admin/settings").get_data(as_text=True)
    assert "Bảo hiểm &amp; thuế" not in settings and "Cách tính lương" not in settings
    assert "Cách giao việc cho tài xế" in settings
    perms = client.get(f"/t/{B}/admin/permissions").get_data(as_text=True)
    assert "Chốt kỳ lương" not in perms and "Lương nhân viên, bảo hiểm" not in perms and "Duyệt tạm ứng" in perms
    users = client.get(f"/t/{B}/admin/users").get_data(as_text=True)
    assert 'value="HR"' not in users
    assert client.get(f"/t/{B}/admin/periods").status_code == 403
    assert client.get(f"/t/{B}/admin/hr").status_code == 403
    assert client.get(f"/t/{B}/admin/me/payslips").status_code == 403
    client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "modules",
                                                "module": keep + ["payroll", "hr"], "backup_auto": "1"})
    assert "Phiếu lương của tôi" in client.get(f"/t/{B}/admin/").get_data(as_text=True)


def test_driver_login_when_attendance_off(mt):
    """App tài xế tải danh mục chấm công khi đăng nhập: module chấm công tắt vẫn phải đăng nhập được."""
    client, registry, store = mt
    token = _console(client)
    keep = ["dispatch", "tracking", "finance", "payroll", "reports", "hr", "plan", "mobile"]
    client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "modules", "module": keep, "backup_auto": "1"})
    pw = registry.reset_admin_password(B, "admin", "test")
    r = client.post(f"/t/{B}/api/v1/auth/login", json={"username": "admin", "password": pw})
    tok = r.get_json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    for path in ("work-types", "areas"):
        r = client.get(f"/t/{B}/api/v1/{path}?active=true", headers=h)
        assert r.status_code == 200 and r.get_json()["items"] == []
    assert client.get(f"/t/{B}/api/v1/attendances", headers=h).status_code == 403
    client.post(f"/console/tenants/{B}", data={"_csrf": token, "action": "modules",
                                                "module": keep + ["attendance"], "backup_auto": "1"})
