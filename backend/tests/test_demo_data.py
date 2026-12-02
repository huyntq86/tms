"""Dữ liệu demo: chỉ thêm mới, không đụng dữ liệu có sẵn; chạy lại không trùng danh mục; đủ trạng thái để thử."""

from sqlalchemy import func, select


def test_demo_data_is_additive(app, seeded):
    from tms.demo_data import create_demo
    from tms.extensions import db
    from tms.models import Customer, Driver, Order, Trip, TripRate, User

    with app.test_request_context("/"):
        before = {m.__name__: db.session.scalar(select(func.count()).select_from(m))
                  for m in (User, Driver, Customer, TripRate)}
        orders_before = set(db.session.scalars(select(Order.id)))
        admin_hash = db.session.scalar(select(User.password_hash).where(User.username == "admin"))
        out = create_demo(lambda *_: None)
        trips = {t.code: t for t in db.session.scalars(select(Trip).where(Trip.code.in_(out.values())))}
        assert trips[out["approved"]].status == "APPROVED"
        assert trips[out["running"]].status == "IN_PROGRESS"
        assert trips[out["assigned"]].status == "ASSIGNED" and trips[out["planned"]].status == "PLANNED"
        after = {m.__name__: db.session.scalar(select(func.count()).select_from(m))
                 for m in (User, Driver, Customer, TripRate)}
        assert after["User"] == before["User"] + 8 and after["Driver"] == before["Driver"] + 3
        # dữ liệu cũ còn nguyên
        assert orders_before <= set(db.session.scalars(select(Order.id)))
        assert db.session.scalar(select(User.password_hash).where(User.username == "admin")) == admin_hash
        # chạy lần 2: không tạo trùng danh mục / tài khoản, chỉ thêm lệnh mới
        out2 = create_demo(lambda *_: None)
        again = {m.__name__: db.session.scalar(select(func.count()).select_from(m))
                 for m in (User, Driver, Customer, TripRate)}
        assert again == after and out2["approved"] != out["approved"]


def test_demo_users_can_log_in(app, seeded, client):
    from tms.demo_data import PASSWORD, create_demo

    with app.test_request_context("/"):
        create_demo(lambda *_: None)
    r = client.post("/api/v1/auth/login", json={"username": "demo_taixe1", "password": PASSWORD})
    assert r.status_code == 200, r.get_json()
