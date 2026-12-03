"""M01: đăng nhập, refresh rotation, logout, khóa tài khoản, RBAC."""


def test_login_and_me(api):
    data = api.login("taixe1")
    assert data["token_type"] == "Bearer" and data["refresh_token"]
    r = api.get("taixe1", "/api/v1/auth/me")
    assert r.status_code == 200 and r.get_json()["role"] == "DRIVER"
    assert "password_hash" not in r.get_json()


def test_wrong_password_and_throttle(client, seeded):
    for _ in range(3):  # TestConfig.LOGIN_MAX_FAILED = 3
        r = client.post("/api/v1/auth/login", json={"username": "taixe1", "password": "sai"})
        assert r.status_code == 401
    r = client.post("/api/v1/auth/login", json={"username": "taixe1", "password": "Demo@123"})
    assert r.status_code == 401 and r.get_json()["error"]["code"] == "LOGIN_THROTTLED"


def test_missing_token_401(client, seeded):
    r = client.get("/api/v1/auth/me")
    assert r.status_code == 401
    assert r.get_json()["error"]["request_id"]


def test_refresh_rotation_and_reuse_detection(api, client):
    t = api.login("taixe1")
    r1 = client.post("/api/v1/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert r1.status_code == 200
    new = r1.get_json()
    assert new["refresh_token"] != t["refresh_token"]
    # Dùng lại refresh token cũ -> bị từ chối và thu hồi cả phiên
    r2 = client.post("/api/v1/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert r2.status_code == 401 and r2.get_json()["error"]["code"] == "TOKEN_REUSED"
    r3 = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new['access_token']}"})
    assert r3.status_code == 401 and r3.get_json()["error"]["code"] == "SESSION_REVOKED"


def test_logout_revokes_tokens(api, client):
    t = api.login("taixe1")
    h = {"Authorization": f"Bearer {t['access_token']}"}
    assert client.post("/api/v1/auth/logout", headers=h).status_code == 204
    assert client.get("/api/v1/auth/me", headers=h).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401


def test_locked_account_cannot_login(api, client):
    t = api.login("taixe1")
    users = api.get("admin", "/api/v1/users?q=taixe1").get_json()["items"]
    uid = users[0]["id"]
    r = api.post("admin", f"/api/v1/users/{uid}/status", json={"status": "LOCKED"})
    assert r.status_code == 200
    # Token đang có bị thu hồi, đăng nhập mới bị từ chối
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {t['access_token']}"}).status_code == 401
    r = client.post("/api/v1/auth/login", json={"username": "taixe1", "password": "Demo@123"})
    assert r.status_code == 401 and r.get_json()["error"]["code"] == "ACCOUNT_LOCKED"


def test_reset_password_forces_change(api, client):
    uid = api.get("admin", "/api/v1/users?q=taixe2").get_json()["items"][0]["id"]
    assert api.post("admin", f"/api/v1/users/{uid}/reset-password", json={"password": "NewPass123"}).status_code == 200
    r = client.post("/api/v1/auth/login", json={"username": "taixe2", "password": "NewPass123"})
    assert r.status_code == 200 and r.get_json()["user"]["must_change_password"] is True


def test_rbac_driver_cannot_manage(api):
    assert api.get("taixe1", "/api/v1/users").status_code == 403
    assert api.post("taixe1", "/api/v1/pricing-rules", json={
        "work_type_id": 1, "area_id": 1, "price": 1, "valid_from": "2030-01-01"}).status_code == 403
    assert api.post("quanly", "/api/v1/pricing-rules", json={
        "work_type_id": 1, "area_id": 1, "price": 1, "valid_from": "2030-01-01"}).status_code == 403
    # Quản trị là quyền cao nhất: không bị chặn vì thiếu quyền (kỳ không tồn tại thì 404)
    assert api.get("admin", "/api/v1/payroll-periods/1/export").status_code in (200, 404)


def test_audit_log_has_no_secrets(api):
    api.post("admin", "/api/v1/users", json={"username": "moi", "password": "Abcdef123", "full_name": "Mới",
                                             "role": "DRIVER"})
    logs = api.get("admin", "/api/v1/audit-logs?action=user.create").get_json()["items"]
    assert logs
    assert "Abcdef123" not in str(logs)
