"""Gói thuê bao: chặn vượt số xe đầu kéo / romooc đang hoạt động (mọi đường thêm / kích hoạt lại)."""

import pytest


@pytest.fixture
def limited(app):
    from sqlalchemy import func, select

    from tms.extensions import db
    from tms.models import Trailer, Vehicle

    with app.app_context():
        nv = db.session.scalar(select(func.count()).select_from(Vehicle).where(Vehicle.status == "ACTIVE"))
        nt = db.session.scalar(select(func.count()).select_from(Trailer).where(Trailer.status == "ACTIVE"))
    app.config["TENANT_MAX_VEHICLES"] = nv + 1
    app.config["TENANT_MAX_TRAILERS"] = nt
    yield nv, nt
    app.config.pop("TENANT_MAX_VEHICLES", None)
    app.config.pop("TENANT_MAX_TRAILERS", None)


def test_vehicle_and_trailer_quota(api, limited):
    nv, nt = limited
    # còn 1 suất xe
    r = api.post("admin", "/api/v1/vehicles", json={"license_plate": "51C-999.01"})
    assert r.status_code == 201, r.get_json()
    vid = r.get_json()["id"]
    r = api.post("admin", "/api/v1/vehicles", json={"license_plate": "51C-999.02"})
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "QUOTA_EXCEEDED"
    assert "tối đa" in r.get_json()["error"]["message"]
    # sửa thông tin xe đang hoạt động vẫn được
    assert api.patch("admin", f"/api/v1/vehicles/{vid}", json={"vehicle_type": "Đầu kéo Mỹ"}).status_code == 200
    # cho 1 xe ngừng hoạt động -> thêm được xe khác; kích hoạt lại xe cũ thì bị chặn
    assert api.patch("admin", f"/api/v1/vehicles/{vid}", json={"status": "INACTIVE"}).status_code == 200
    r2 = api.post("admin", "/api/v1/vehicles", json={"license_plate": "51C-999.03"})
    assert r2.status_code == 201
    r = api.patch("admin", f"/api/v1/vehicles/{vid}", json={"status": "ACTIVE"})
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "QUOTA_EXCEEDED"
    # romooc đã đủ hạn mức (qua danh mục chung)
    r = api.post("admin", "/api/v1/res/trailers", json={"plate": "51R-999.01", "trailer_type": "Sàn 40'"})
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "QUOTA_EXCEEDED"


def test_no_limit_by_default(api):
    for i in range(3):
        assert api.post("admin", "/api/v1/vehicles", json={"license_plate": f"51C-888.0{i}"}).status_code == 201


def test_quota_shown_on_fleet_page(app, api, limited):
    from .test_admin_web import _web_login

    c = app.test_client()
    _web_login(c, "admin")
    assert "Gói dịch vụ".encode() in c.get("/admin/vehicles").data
    assert "romooc đang hoạt động".encode() in c.get("/admin/r/trailers").data
