"""Lệnh quản trị: flask create-admin, flask seed-demo."""

from datetime import date
from decimal import Decimal

import click
from sqlalchemy import select

from .common.timeutil import business_date
from .extensions import db
from .models import Role, User


def register_cli(app):
    @app.cli.command("create-admin")
    @click.option("--username", default="admin")
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    @click.option("--full-name", default="Quản trị hệ thống")
    def create_admin(username, password, full_name):
        """Tạo tài khoản Admin đầu tiên."""
        from .services import user_service

        u = user_service.create_user(username, password, full_name, Role.ADMIN)
        u.must_change_password = False
        db.session.commit()
        click.echo(f"Đã tạo admin: {u.username}")

    @app.cli.command("seed-demo")
    def seed_demo():
        """Dữ liệu mẫu theo SRS mục 10 (chỉ dùng cho dev/staging)."""
        if db.session.scalar(select(User).where(User.username == "admin")):
            click.echo("Đã có dữ liệu, bỏ qua.")
            return
        seed(db)
        click.echo("Đã tạo dữ liệu mẫu. Mật khẩu mọi tài khoản: Demo@123")


def seed(db_):
    from .services import catalog_service, fleet_service, user_service

    pw = "Demo@123"
    team = user_service.create_team("DOI1", "Đội xe 1")
    users = {}
    for username, name, role in [
        ("admin", "Quản trị", Role.ADMIN), ("ketoan", "Kế toán", Role.ACCOUNTANT),
        ("chotky", "Người chốt kỳ", Role.CLOSER), ("quanly", "Quản lý đội 1", Role.MANAGER),
        ("taixe1", "Nguyễn Văn A", Role.DRIVER), ("taixe2", "Trần Văn B", Role.DRIVER),
    ]:
        u = user_service.create_user(username, pw, name, role, [team.id] if role == Role.MANAGER else [])
        u.must_change_password = False
        users[username] = u
    db_.session.commit()

    v1 = fleet_service.create_vehicle("51C-123.45", "Đầu kéo")
    v2 = fleet_service.create_vehicle("51C-678.90", "Đầu kéo")
    fleet_service.create_vehicle("51D-111.22", "Đầu kéo dự phòng")
    d1 = fleet_service.create_driver("TX001", "Nguyễn Văn A", "0900000001", team.id, users["taixe1"].id)
    d2 = fleet_service.create_driver("TX002", "Trần Văn B", "0900000002", team.id, users["taixe2"].id)
    start = date(business_date().year, 1, 1)
    fleet_service.create_assignment(d1.id, v1.id, start)
    fleet_service.create_assignment(d2.id, v2.id, start)

    t20 = catalog_service.create_work_type("CONT20", "Container 20ft", "container")
    t40 = catalog_service.create_work_type("CONT40", "Container 40ft", "container")
    cl = catalog_service.create_area("CATLAI", "Cát Lái")
    bd = catalog_service.create_area("BINHDUONG", "Bình Dương")
    dn = catalog_service.create_area("DONGNAI", "Đồng Nai")
    admin_id = users["ketoan"].id
    for wt, ar, price in [(t20, cl, 150000), (t20, bd, 200000), (t20, dn, 250000),
                          (t40, cl, 200000), (t40, bd, 250000), (t40, dn, 300000)]:
        catalog_service.create_rule(wt.id, ar.id, Decimal(price), start, actor_id=admin_id)
