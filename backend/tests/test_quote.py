"""Cổng báo giá khách hàng: gửi yêu cầu -> tính tuyến -> đề xuất giá -> định giá -> duyệt -> khách đồng ý -> tạo lệnh."""

import re
from datetime import date
from decimal import Decimal

import pytest

from tms.services import quote_service

OSRM = {"code": "Ok", "routes": [
    {"distance": 61800, "duration": 4500, "geometry": {"coordinates": [[106.67, 11.045], [106.72, 10.90], [106.788, 10.7626]]}},
    {"distance": 58300, "duration": 4900, "geometry": {"coordinates": [[106.67, 11.045], [106.788, 10.7626]]}},
]}


@pytest.fixture
def fake_map(monkeypatch):
    calls = []

    def fake(url, timeout=12):
        calls.append(url)
        if "/route/" in url:
            return OSRM
        return [{"display_name": "KCN Sóng Thần, Dĩ An, Bình Dương", "lat": "10.90", "lon": "106.75"}]

    monkeypatch.setattr(quote_service, "_http_json", fake)
    return calls


BODY = {"kind": "EXPORT", "company_name": "Công ty May Bình Dương", "contact_name": "Chị Lan", "phone": "0909 123 456",
        "origin_text": "Kho May Bình Dương", "origin_lat": 11.0451, "origin_lng": 106.6701,
        "dest_text": "Cảng Cát Lái", "dest_lat": 10.7626, "dest_lng": 106.7880,
        "containers": [{"size_type": "40HC", "qty": 2}, {"size_type": "20DC", "qty": 1}, {"size_type": "XX", "qty": 3}]}


def _csrf(client, url="/bao-gia"):
    r = client.get(url)
    assert r.status_code == 200
    return re.search(r'name="csrf" content="([^"]+)"', r.get_data(as_text=True)).group(1)


def _web_login(client, username):
    r = client.get("/admin/login")
    token = re.search(rb'name="_csrf" value="([^"]+)"', r.data).group(1).decode()
    r = client.post("/admin/login", data={"_csrf": token, "username": username, "password": "Demo@123"})
    assert r.status_code == 302
    r = client.get("/admin/notifications")
    return re.search(rb'name="_csrf" value="([^"]+)"', r.data).group(1).decode() if b'name="_csrf"' in r.data else \
        re.search(rb'name="csrf-token" content="([^"]+)"', r.data).group(1).decode()


def test_quote_portal_full_flow(app, client, seeded, fake_map):
    from tms.extensions import db
    from tms.models import Notification, QuoteRequest, TripRate, User
    from tms.services import settings_service

    with app.app_context():
        settings_service.set_value("quote.price_per_km_40", 30000)
        settings_service.set_value("quote.price_per_km_20", 20000)
        db.session.commit()
    pub = app.test_client()
    tok = _csrf(pub)
    # chưa có CSRF -> từ chối
    assert pub.post("/bao-gia", json=BODY).status_code == 400
    # tìm địa chỉ: cảng / depot trong danh mục trước, kho của khách khác không lộ ra
    items = pub.get("/bao-gia/dia-chi?q=Cát Lái").get_json()["items"]
    assert items[0]["known"] and items[0]["label"].startswith("Cảng Cát Lái")
    assert not any("Kho Công ty" in i["label"] for i in pub.get("/bao-gia/dia-chi?q=Kho").get_json()["items"])
    # xem trước tuyến: chọn phương án ngắn nhất
    r = pub.post("/bao-gia/tuyen-duong", json=BODY, headers={"X-CSRF-Token": tok}).get_json()
    assert r["km"] == 58.3 and r["source"] == "osrm"
    # thiếu thông tin
    bad = pub.post("/bao-gia", json={**BODY, "phone": "12", "containers": []}, headers={"X-CSRF-Token": tok})
    assert bad.status_code == 422 and "phone" in bad.get_json()["error"]["field_errors"]
    r = pub.post("/bao-gia", json=BODY, headers={"X-CSRF-Token": tok})
    assert r.status_code == 201, r.get_json()
    url = r.get_json()["url"]
    with app.app_context():
        q = db.session.scalar(db.select(QuoteRequest))
        assert q.route_km == 58.3 and q.phone == "0909123456" and len(q.containers) == 2
        assert q.customer_id is not None  # khớp khách cũ theo tên
        assert q.origin_location.code == "KHOKH001" and q.dest_location.code == "CATLAI"
        # đề xuất theo km: 2×40' × 58,3 × 30.000 + 1×20' × 58,3 × 20.000 (làm tròn 10.000)
        assert q.suggested_price == Decimal(3500000) + Decimal(1170000)
        qid = q.id
        assert db.session.scalar(db.select(db.func.count(Notification.id)).where(Notification.kind == "quote.new")) > 0
    # khách chưa thấy giá
    page = pub.get(url).get_data(as_text=True)
    assert "đang kiểm tra" in page and "4.670.000" not in page

    # bảng giá bán theo tuyến được ưu tiên hơn giá theo km
    with app.app_context():
        q = db.session.get(QuoteRequest, qid)
        db.session.add(TripRate(rate_kind="REVENUE", scope="TRIP", job_type="EXPORT", size_group="40", basis="ROUTE",
                                from_location_id=q.origin_location_id, to_location_id=q.dest_location_id,
                                unit="PER_CONTAINER", price=Decimal(2500000), valid_from=date(2020, 1, 1)))
        db.session.commit()
        dd = db.session.scalar(db.select(User).where(User.username == "dieudo"))
        q = quote_service.reprice(dd, qid, None)
        assert q.suggest_detail[0]["amount"] == "5000000" and "giá tuyến" in q.suggest_detail[0]["how"]
        assert q.suggested_price == Decimal(5000000 + 1170000)

    # điều độ định giá; người định giá không tự duyệt
    tk = _web_login(client, "dieudo")
    r = client.post(f"/admin/quotes/{qid}", data={"_csrf": tk, "action": "price", "price": "6.000.000",
                                                    "price_note": "Chưa gồm VAT", "km_for_price": "58.3"})
    assert r.status_code == 302
    with app.app_context():
        q = db.session.get(QuoteRequest, qid)
        assert q.status == "PENDING" and q.price == Decimal(6000000)
        dd = db.session.scalar(db.select(User).where(User.username == "dieudo"))
        from tms.common.errors import AppError

        with pytest.raises(AppError):
            quote_service.approve(dd, qid)
    assert "6.000.000" not in pub.get(url).get_data(as_text=True)
    assert client.get("/admin/quotes").status_code == 200
    assert client.get(f"/admin/quotes/{qid}").status_code == 200

    # quản lý đội duyệt
    c2 = app.test_client()
    tk2 = _web_login(c2, "quanly")
    assert "Duyệt – cho khách xem giá" in c2.get(f"/admin/quotes/{qid}").get_data(as_text=True)
    assert c2.post(f"/admin/quotes/{qid}", data={"_csrf": tk2, "action": "approve"}).status_code == 302
    page = pub.get(url).get_data(as_text=True)
    assert "6.000.000" in page and "Đồng ý báo giá" in page

    # khách đồng ý
    token = url.rsplit("/", 1)[1]
    r = pub.post(f"/bao-gia/{token}/phan-hoi", json={"accept": True, "note": "Ok, chạy thứ 2"},
                 headers={"X-CSRF-Token": tok})
    assert r.status_code == 200
    assert pub.post(f"/bao-gia/{token}/phan-hoi", json={"accept": False}, headers={"X-CSRF-Token": tok}).status_code == 409

    # tạo lệnh điều độ từ báo giá: điền sẵn, lưu xong báo giá chuyển "Đã tạo lệnh"
    page = client.get(f"/admin/dispatch/new?quote={qid}").get_data(as_text=True)
    assert "Tạo lệnh từ báo giá" in page and 'name="quote_id"' in page
    with app.app_context():
        q = db.session.get(QuoteRequest, qid)
        form = {"_csrf": tk, "kind": "EXPORT", "ref_no": "BKQ001", "customer_id": str(q.customer_id),
                "c_size": ["40HC", "20DC"], "c_qty": ["2", "1"], "c_no": ["", ""], "c_weight": ["", ""],
                "loc_b_id": str(q.origin_location_id), "loc_c_id": str(q.dest_location_id), "quote_id": str(qid)}
    r = client.post("/admin/dispatch/new", data=form)
    assert r.status_code == 302
    with app.app_context():
        q = db.session.get(QuoteRequest, qid)
        assert q.status == "ORDERED" and q.order_id


def test_quote_route_fallback_and_limits(app, seeded, monkeypatch):
    from tms.extensions import db
    from tms.models import QuoteRequest
    from tms.services import settings_service

    def boom(url, timeout=12):
        raise OSError("no network")

    monkeypatch.setattr(quote_service, "_http_json", boom)
    with app.app_context():
        r = quote_service.route((11.0451, 106.6701), (10.7626, 106.7880))
        assert r["source"] == "estimate" and 40 < r["km"] < 50
        # chưa có giá: không đề xuất, nhân viên nhập tay
        q = quote_service.create(BODY, ip="1.2.3.4")
        assert q.suggested_price is None and "nhập giá tay" in q.suggest_detail[0]["how"]
        # chống gửi dồn theo IP
        for _ in range(quote_service.MAX_PER_HOUR_PER_IP - 1):
            quote_service.create(BODY, ip="1.2.3.4")
        from tms.common.errors import AppError

        with pytest.raises(AppError):
            quote_service.create(BODY, ip="1.2.3.4")
        assert db.session.scalar(db.select(db.func.count(QuoteRequest.id))) == quote_service.MAX_PER_HOUR_PER_IP
        # tắt cổng
        settings_service.set_value("quote.public_enabled", False)
        db.session.commit()
        with pytest.raises(AppError):
            quote_service.create(BODY, ip="5.6.7.8")


def test_quote_module_off_hides_portal(app, client, seeded):
    from tms.modules import module_for_path

    assert module_for_path("/bao-gia") == "quote" and module_for_path("/admin/quotes/3") == "quote"
    assert module_for_path("/bao-giaxyz") is None
