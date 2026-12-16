"""Thông báo đẩy về điện thoại qua Firebase Cloud Messaging (API HTTP v1).

Cấu hình (chỉ trên máy chủ, không đưa vào mã nguồn):
  FCM_SERVICE_ACCOUNT_FILE  đường dẫn file khóa tài khoản dịch vụ Firebase (JSON),
                            mặc định /run/tms-secrets/firebase-service-account.json
  FCM_SERVICE_ACCOUNT_B64   hoặc: nội dung file JSON mã hóa base64 (một dòng trong .env)
Không có cấu hình thì bỏ qua (thông báo vẫn hiện trong chuông web / danh sách trên app).

Gửi sau khi giao dịch đã commit, trong luồng nền: thao tác của người dùng không phải chờ Google trả lời.
Mã thiết bị đã gỡ app / hết hạn (UNREGISTERED) được xóa tự động.
"""

from __future__ import annotations

import atexit
import base64
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request

import jwt
from flask import current_app, has_app_context
from sqlalchemy import delete, event, select
from sqlalchemy.orm import Session

from ..extensions import db
from ..models import PushDevice

log = logging.getLogger("tms.push")

DEFAULT_FILE = "/run/tms-secrets/firebase-service-account.json"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_lock = threading.Lock()
_cred: dict | None = None
_cred_src: str | None = None
_token: tuple[str, float] | None = None  # (access token, hết hạn lúc)


def _load_credentials() -> dict | None:
    global _cred, _cred_src
    b64 = os.getenv("FCM_SERVICE_ACCOUNT_B64", "").strip()
    path = os.getenv("FCM_SERVICE_ACCOUNT_FILE", "").strip() or DEFAULT_FILE
    src = "b64:" + b64[:16] if b64 else "file:" + path
    if _cred_src == src:
        return _cred
    cred = None
    try:
        if b64:
            cred = json.loads(base64.b64decode(b64))
        elif os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                cred = json.load(f)
    except Exception as e:  # noqa: BLE001
        log.warning("fcm_credentials_invalid", extra={"error": str(e)[:200]})
        cred = None
    if cred and not all(cred.get(k) for k in ("project_id", "client_email", "private_key")):
        log.warning("fcm_credentials_incomplete")
        cred = None
    _cred, _cred_src = cred, src
    return cred


def configured() -> bool:
    return _load_credentials() is not None


def project_id() -> str | None:
    c = _load_credentials()
    return c["project_id"] if c else None


def _post_json(url: str, payload: dict, headers: dict, timeout: int = 10) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - địa chỉ Google cố định
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read() or b"{}")
        except ValueError:
            body = {}
        return e.code, body


def _access_token() -> str | None:
    """Đổi khóa tài khoản dịch vụ lấy access token OAuth2 (JWT RS256), giữ lại ~55 phút."""
    global _token
    cred = _load_credentials()
    if not cred:
        return None
    with _lock:
        if _token and _token[1] > time.time() + 60:
            return _token[0]
        now = int(time.time())
        assertion = jwt.encode({"iss": cred["client_email"], "scope": SCOPE, "aud": cred.get("token_uri") or
                                "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3600},
                               cred["private_key"], algorithm="RS256")
        status, body = _post_json(cred.get("token_uri") or "https://oauth2.googleapis.com/token",
                                  {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion}, {})
        if status != 200 or "access_token" not in body:
            log.warning("fcm_oauth_failed", extra={"status": status, "error": str(body)[:200]})
            return None
        _token = (body["access_token"], now + int(body.get("expires_in", 3600)))
        return _token[0]


def send_one(token: str, title: str, body: str | None, data: dict | None = None) -> str:
    """Gửi một thông báo. Trả về 'ok', 'invalid' (mã thiết bị không còn dùng được) hoặc 'error'."""
    access = _access_token()
    if not access:
        return "error"
    msg = {
        "token": token,
        "notification": {"title": title[:200], "body": (body or "")[:500]},
        "data": {k: str(v) for k, v in (data or {}).items() if v is not None},
        "android": {"priority": "HIGH", "notification": {"sound": "default", "default_vibrate_timings": True,
                                                         "notification_priority": "PRIORITY_HIGH"}},
    }
    status, res = _post_json(f"https://fcm.googleapis.com/v1/projects/{project_id()}/messages:send",
                             {"message": msg}, {"Authorization": f"Bearer {access}"})
    if status == 200:
        return "ok"
    err = json.dumps(res)
    if status in (400, 404) and ("UNREGISTERED" in err or "registration-token-not-registered" in err
                                 or "INVALID_ARGUMENT" in err and "token" in err.lower()):
        return "invalid"
    log.warning("fcm_send_failed", extra={"status": status, "error": err[:300]})
    return "error"


# ------------------------------------------------------------------ hàng đợi theo giao dịch

def queue(user_ids, title: str, body: str | None, data: dict | None = None) -> None:
    """Ghi nhận thông báo đẩy cho giao dịch hiện tại; gửi khi giao dịch commit (rollback thì hủy)."""
    if not configured():
        return
    ids = sorted({u for u in user_ids if u})
    if not ids:
        return
    tokens = list(db.session.scalars(select(PushDevice.token).where(PushDevice.user_id.in_(ids))))
    if not tokens:
        return
    db.session.info.setdefault("tms_push", []).append((tokens, title, body, data or {}))


def _flush(items: list, app) -> None:
    invalid: list[str] = []
    for tokens, title, body, data in items:
        for t in tokens:
            try:
                if send_one(t, title, body, data) == "invalid":
                    invalid.append(t)
            except Exception as e:  # noqa: BLE001 - mạng ngoài, không làm hỏng nghiệp vụ
                log.warning("fcm_push_error", extra={"error": str(e)[:200]})
    if invalid and app is not None:
        with app.app_context():
            db.session.execute(delete(PushDevice).where(PushDevice.token.in_(invalid)))
            db.session.commit()


@event.listens_for(Session, "after_commit")
def _after_commit(session):
    items = session.info.pop("tms_push", None)
    if not items:
        return
    app = current_app._get_current_object() if has_app_context() else None  # noqa: SLF001
    if app is not None and app.config.get("TESTING"):
        app.extensions.setdefault("tms_push_sent", []).extend(items)  # kiểm thử: không gọi mạng
        return
    th = threading.Thread(target=_flush, args=(items, app), daemon=True, name="fcm-push")
    _threads.append(th)
    th.start()
    _threads[:] = [t for t in _threads if t.is_alive()]


_threads: list[threading.Thread] = []


@atexit.register
def _drain():
    """Tiến trình ngắn (cảnh báo định kỳ chạy bằng lệnh flask) chờ gửi xong trước khi thoát (tối đa 20 giây)."""
    deadline = time.time() + 20
    for t in list(_threads):
        t.join(max(0.0, deadline - time.time()))


@event.listens_for(Session, "after_rollback")
def _after_rollback(session):
    session.info.pop("tms_push", None)


# ------------------------------------------------------------------ thiết bị

def register(user_id: int, token: str, platform: str = "android", app_version: str | None = None) -> PushDevice:
    from ..common.timeutil import utcnow

    token = token.strip()
    dev = db.session.scalar(select(PushDevice).where(PushDevice.token == token))
    if dev is None:
        dev = PushDevice(token=token, user_id=user_id)
        db.session.add(dev)
    dev.user_id, dev.platform, dev.app_version, dev.last_seen_at = user_id, platform[:16], (app_version or "")[:32] or None, utcnow()
    db.session.commit()
    return dev


def unregister(token: str, user_id: int | None = None) -> None:
    stmt = delete(PushDevice).where(PushDevice.token == token.strip())
    if user_id is not None:
        stmt = stmt.where(PushDevice.user_id == user_id)
    db.session.execute(stmt)
    db.session.commit()


def devices_of(user_id: int) -> list[PushDevice]:
    return list(db.session.scalars(select(PushDevice).where(PushDevice.user_id == user_id)
                                   .order_by(PushDevice.last_seen_at.desc())))
