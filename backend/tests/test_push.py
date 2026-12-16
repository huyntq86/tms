"""Thông báo đẩy Firebase: đăng ký mã thiết bị, gửi sau commit (rollback thì hủy), xóa mã hết hạn."""

import pytest

from tms.services import push_service

FAKE = {"project_id": "tms-test", "client_email": "svc@tms-test.iam.gserviceaccount.com", "private_key": "x"}


@pytest.fixture
def fcm(monkeypatch, app):
    monkeypatch.setattr(push_service, "_load_credentials", lambda: FAKE)
    app.extensions["tms_push_sent"] = []
    return app.extensions["tms_push_sent"]


def test_register_and_push_after_commit(app, api, fcm):
    r = api.post("taixe1", "/api/v1/me/push-token", json={"token": "tok-taixe1-" + "x" * 20, "app_version": "0.16.0"})
    assert r.status_code == 200 and r.get_json()["push_enabled"]
    # cùng máy đăng nhập tài khoản khác: mã chuyển sang người mới
    api.post("taixe2", "/api/v1/me/push-token", json={"token": "tok-taixe1-" + "x" * 20})
    api.post("taixe1", "/api/v1/me/push-token", json={"token": "tok-taixe1-" + "x" * 20})
    from tms.extensions import db
    from tms.models import PushDevice, User
    from tms.services import notify_service

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(PushDevice.id))) == 1
        uid = db.session.scalar(db.select(User.id).where(User.username == "taixe1"))
        notify_service.notify([uid], "trip.assigned", "Lệnh mới CH001", "Cát Lái → Bình Dương", link="/trips/1")
        assert fcm == []  # chưa commit: chưa gửi
        db.session.commit()
        assert len(fcm) == 1
        tokens, title, body, data = fcm[0]
        assert tokens == ["tok-taixe1-" + "x" * 20] and title == "Lệnh mới CH001" and data["link"] == "/trips/1"
        notify_service.notify([uid], "trip.assigned", "Bị hủy", None)
        db.session.rollback()
        db.session.commit()
        assert len(fcm) == 1  # rollback: không gửi
    # đăng xuất: bỏ mã
    assert api.client.delete("/api/v1/me/push-token", json={"token": "tok-taixe1-" + "x" * 20},
                             headers=api.h("taixe1")).status_code == 204
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(PushDevice.id))) == 0


def test_invalid_tokens_removed(app, api, fcm, monkeypatch):
    api.post("taixe1", "/api/v1/me/push-token", json={"token": "tok-dead-" + "y" * 20})
    api.post("taixe1", "/api/v1/me/push-token", json={"token": "tok-live-" + "z" * 20})
    monkeypatch.setattr(push_service, "send_one", lambda t, *a, **k: "invalid" if "dead" in t else "ok")
    push_service._flush([(["tok-dead-" + "y" * 20, "tok-live-" + "z" * 20], "T", "B", {})], app)
    from tms.extensions import db
    from tms.models import PushDevice

    with app.app_context():
        assert [d.token[:8] for d in db.session.scalars(db.select(PushDevice))] == ["tok-live"]


def test_not_configured_is_silent(app, api, monkeypatch):
    monkeypatch.setattr(push_service, "_load_credentials", lambda: None)
    r = api.post("taixe1", "/api/v1/me/push-token", json={"token": "tok-" + "q" * 30})
    assert r.status_code == 200 and r.get_json()["push_enabled"] is False


def test_send_one_http_v1(monkeypatch):
    """Ký JWT bằng khóa tài khoản dịch vụ -> access token -> gọi FCM v1 đúng dự án, đúng định dạng."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    monkeypatch.setattr(push_service, "_load_credentials", lambda: {**FAKE, "private_key": key})
    monkeypatch.setattr(push_service, "_token", None)
    calls = []

    def fake_post(url, payload, headers, timeout=10):
        calls.append((url, payload, headers))
        if "oauth2" in url:
            return 200, {"access_token": "ya29.test", "expires_in": 3600}
        if payload["message"]["token"] == "gone":
            return 404, {"error": {"status": "NOT_FOUND", "details": [{"errorCode": "UNREGISTERED"}]}}
        return 200, {"name": "projects/tms-test/messages/1"}

    monkeypatch.setattr(push_service, "_post_json", fake_post)
    assert push_service.send_one("abc", "Tiêu đề", "Nội dung", {"link": "/trips/2", "x": None}) == "ok"
    assert push_service.send_one("gone", "T", None) == "invalid"
    url, payload, headers = calls[1]
    assert url == "https://fcm.googleapis.com/v1/projects/tms-test/messages:send"
    assert headers["Authorization"] == "Bearer ya29.test"
    assert payload["message"]["data"] == {"link": "/trips/2"} and payload["message"]["android"]["priority"] == "HIGH"
    assert sum("oauth2" in c[0] for c in calls) == 1  # access token được giữ lại
