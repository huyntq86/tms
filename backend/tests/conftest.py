import uuid
from datetime import date

import pytest
from sqlalchemy import text

from tms import create_app
from tms.extensions import db as _db


@pytest.fixture(scope="session")
def app():
    app = create_app("test")
    with app.app_context():
        # Dựng schema bằng chính migration để kiểm thử cả exclusion constraint
        from flask_migrate import upgrade

        _db.session.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
        _db.session.commit()
        upgrade()
    yield app


@pytest.fixture(autouse=True)
def clean_db(app):
    with app.app_context():
        tables = ", ".join(f'"{t.name}"' for t in _db.metadata.sorted_tables)
        _db.session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        _db.session.commit()
        yield
        _db.session.remove()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def seeded(app):
    from tms.cli import seed

    with app.app_context():
        seed(_db)
    return True


class Api:
    def __init__(self, client):
        self.client = client
        self.tokens = {}

    def login(self, username, password="Demo@123"):
        r = self.client.post("/api/v1/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.get_json()
        self.tokens[username] = r.get_json()
        return r.get_json()

    def h(self, username, idem=None):
        if username not in self.tokens:
            self.login(username)
        headers = {"Authorization": f"Bearer {self.tokens[username]['access_token']}"}
        if idem is not None:
            headers["Idempotency-Key"] = idem
        return headers

    def get(self, user, url, **kw):
        return self.client.get(url, headers=self.h(user), **kw)

    def post(self, user, url, json=None, idem=None, **kw):
        return self.client.post(url, json=json if json is not None else {}, headers=self.h(user, idem), **kw)

    def patch(self, user, url, json=None):
        return self.client.patch(url, json=json or {}, headers=self.h(user))

    def delete(self, user, url):
        return self.client.delete(url, headers=self.h(user))

    # ---- luồng nghiệp vụ hay dùng ----
    def checkin(self, user="taixe1", **body):
        return self.post(user, "/api/v1/attendances/check-in", json=body, idem=str(uuid.uuid4()))

    def add(self, att_id, wt, area, qty, user="taixe1"):
        return self.post(user, f"/api/v1/attendances/{att_id}/details",
                         json={"work_type_id": wt, "area_id": area, "quantity": qty})

    def submit(self, att_id, user="taixe1"):
        att = self.get(user, f"/api/v1/attendances/{att_id}").get_json()
        return self.post(user, f"/api/v1/attendances/{att_id}/submit", json={"version": att["version"]})

    def approve(self, att_id, user="quanly"):
        return self.post(user, f"/api/v1/attendances/{att_id}/approve")

    def period_version(self, pid):
        return self.get("ketoan", f"/api/v1/payroll-periods/{pid}").get_json()["version"]

    def calc_approve_close(self, pid):
        r = self.post("ketoan", f"/api/v1/payroll-periods/{pid}/calculate")
        assert r.status_code == 200, r.get_json()
        r = self.post("chotky", f"/api/v1/payroll-periods/{pid}/approve", json={"version": self.period_version(pid)})
        assert r.status_code == 200, r.get_json()
        r = self.post("chotky", f"/api/v1/payroll-periods/{pid}/close", json={"version": self.period_version(pid)})
        return r


@pytest.fixture
def api(client, seeded):
    return Api(client)


@pytest.fixture
def on_day(monkeypatch):
    """Giả lập ngày nghiệp vụ hiện tại."""

    def _set(d: date):
        monkeypatch.setattr("tms.services.attendance_service.business_date", lambda *a, **k: d)

    return _set


# id theo dữ liệu seed: CONT20=1, CONT40=2; CATLAI=1, BINHDUONG=2, DONGNAI=3; xe 51D-111.22 = 3
CONT20, CONT40 = 1, 2
CATLAI, BINHDUONG, DONGNAI = 1, 2, 3
SPARE_VEHICLE = 3


@pytest.fixture(autouse=True)
def _no_night_surcharge(monkeypatch):
    """Phụ phí chạy đêm (22h – 5h) tính theo giờ thật: tắt trong test để kết quả không phụ thuộc giờ chạy test."""
    from tms.services import pay_engine

    monkeypatch.setattr(pay_engine, "_in_window", lambda *a, **k: False)
