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

    @app.cli.command("set-password")
    @click.option("--username", default="admin")
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    def set_password(username, password):
        """Đặt lại mật khẩu (quên mật khẩu admin), mở khóa tài khoản, thu hồi các phiên cũ."""
        from .common.security import hash_password, validate_password_strength
        from .services.auth_service import revoke_all_sessions

        errs = validate_password_strength(password)
        if errs:
            raise click.UsageError("; ".join(errs))
        u = db.session.scalar(select(User).where(User.username == username))
        if not u:
            raise click.UsageError(f"Không có tài khoản {username}")
        u.password_hash = hash_password(password)
        u.failed_logins, u.locked_until, u.status = 0, None, "ACTIVE"
        revoke_all_sessions(u.id, "password_reset")
        db.session.commit()
        click.echo(f"Đã đặt lại mật khẩu cho {username}")

    @app.cli.command("run-alerts")
    def run_alerts():
        """Cảnh báo định kỳ (giấy tờ, bảo trì, cắt máng, chuyến, ca, tạm ứng) + xóa vị trí cũ. Cron 15 phút."""
        from .services import alerts_service

        click.echo(alerts_service.run_all())

    @app.cli.command("demo-data")
    def demo_data_cmd():
        """Thêm dữ liệu demo để thử quy trình (giữ nguyên dữ liệu đang có; chạy lại được)."""
        from .demo_data import create_demo

        with app.test_request_context("/"):
            create_demo(click.echo)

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

    seed_v2(db_, team, users, {"CATLAI": cl.id, "BINHDUONG": bd.id, "DONGNAI": dn.id}, start, [d1, d2])
    seed_v3(db_, users, start)


def seed_v3(db_, users, start):
    """Dữ liệu mẫu v0.3: tài khoản nhân sự, phòng ban, chức danh, 2 nhân viên văn phòng có hợp đồng."""
    from .models import (
        AllowanceType,
        Department,
        Employee,
        EmployeeAllowance,
        EmployeeContract,
        EmployeeDependant,
        Position,
    )
    from .services import user_service

    u = user_service.create_user("nhansu", "Demo@123", "Nhân sự", Role.HR, [])
    u.must_change_password = False
    users["nhansu"] = u
    s = db_.session
    dep = [Department(code="DIEUDO", name="Phòng điều độ"), Department(code="KETOAN", name="Phòng kế toán"),
           Department(code="DOIXE", name="Đội xe")]
    pos = [Position(code="NV", name="Nhân viên"), Position(code="TP", name="Trưởng phòng"),
           Position(code="TX", name="Tài xế")]
    s.add_all(dep + pos)
    meal = AllowanceType(code="ANTRUA", name="Phụ cấp ăn trưa", taxable=False)
    phone = AllowanceType(code="DIENTHOAI", name="Phụ cấp điện thoại", taxable=True)
    s.add_all([meal, phone])
    s.flush()
    e1 = Employee(code="NV001", full_name="Lê Thị Kế Toán", department_id=dep[1].id, position_id=pos[1].id,
                  user_id=users["ketoan"].id, hire_date=start, status="ACTIVE", tax_code="8000000001",
                  insurance_enabled=True, pit_resident=True)
    e2 = Employee(code="NV002", full_name="Phạm Văn Điều Độ", department_id=dep[0].id, position_id=pos[0].id,
                  user_id=users["dieudo"].id, hire_date=start, status="ACTIVE", insurance_enabled=True,
                  pit_resident=True)
    s.add_all([e1, e2])
    s.flush()
    s.add_all([
        EmployeeContract(employee_id=e1.id, number="HD001", kind="INDEFINITE", start_date=start,
                         base_salary=Decimal(30000000), insurance_salary=Decimal(20000000)),
        EmployeeContract(employee_id=e2.id, number="HD002", kind="FIXED", start_date=start,
                         end_date=date(start.year, 12, 31), base_salary=Decimal(12000000)),
        EmployeeDependant(employee_id=e1.id, full_name="Con Kế Toán", relation="Con", valid_from=start),
        EmployeeAllowance(employee_id=e1.id, allowance_type_id=meal.id, amount=Decimal(730000), valid_from=start),
        EmployeeAllowance(employee_id=e2.id, allowance_type_id=meal.id, amount=Decimal(730000), valid_from=start),
        EmployeeAllowance(employee_id=e2.id, allowance_type_id=phone.id, amount=Decimal(300000), valid_from=start),
    ])
    s.commit()


def seed_v2(db_, team, users, areas, start, drivers):
    """Dữ liệu mẫu v0.2: vai trò điều độ / trưởng ca / thủ quỹ, khách hàng, hãng tàu, địa điểm, romooc,
    loại chi phí, bảng giá chuyến, phụ phí, hồ sơ lương."""
    from .models import (
        Customer,
        ExpenseCategory,
        Location,
        Partner,
        SalaryProfile,
        ShippingLine,
        SurchargeRule,
        Trailer,
        TripRate,
    )
    from .services import user_service

    for username, name, role in [("dieudo", "Điều độ viên", Role.DISPATCHER),
                                 ("truongca", "Trưởng ca điều độ", Role.SHIFT_LEAD),
                                 ("thuquy", "Thủ quỹ", Role.CASHIER)]:
        u = user_service.create_user(username, "Demo@123", name, role, [team.id] if role != Role.CASHIER else [])
        u.must_change_password = False
        users[username] = u
    s = db_.session
    cust = Customer(code="KH001", name="Công ty May Bình Dương", tax_code="3700000001")
    s.add_all([cust, Partner(code="NX001", name="Vận tải Đối tác A"),
               ShippingLine(code="MSK", name="Maersk"), ShippingLine(code="ONE", name="Ocean Network Express")])
    s.flush()
    locs = [
        Location(code="CATLAI", name="Cảng Cát Lái", kind="PORT", area_id=areas["CATLAI"], lat=10.7626, lng=106.7880,
                 radius_m=1500),
        Location(code="ICDTANAN", name="ICD Tân Cảng Sóng Thần", kind="DEPOT", area_id=areas["BINHDUONG"],
                 lat=10.8962, lng=106.7406, radius_m=800),
        Location(code="KHOKH001", name="Kho Công ty May Bình Dương", kind="WAREHOUSE", customer_id=cust.id,
                 area_id=areas["BINHDUONG"], lat=11.0450, lng=106.6700, radius_m=300),
        Location(code="BAIXE", name="Bãi xe công ty", kind="YARD", area_id=areas["CATLAI"], lat=10.8000,
                 lng=106.7500, radius_m=300, allow_checkin=True),
    ]
    s.add_all(locs)
    s.add_all([Trailer(plate="51R-001.11", plate_normalized="51R00111", trailer_type="Sàn 40'"),
               Trailer(plate="51R-002.22", plate_normalized="51R00222", trailer_type="Xương 40'")])
    # Loại chi phí mặc định (migration 0004 cũng tạo cho CSDL thật): chỉ bổ sung loại còn thiếu
    from .services.expense_defaults import DEFAULTS

    have = set(s.scalars(select(ExpenseCategory.code)))
    s.add_all([ExpenseCategory(code=code, name=name, requires_invoice=inv, report_group=grp)
               for code, name, inv, grp in DEFAULTS if code not in have])
    for job, size, price in [("EXPORT", "20", 600000), ("EXPORT", "40", 800000), ("IMPORT", "20", 600000),
                             ("IMPORT", "40", 800000), ("ANY", None, 500000)]:
        s.add(TripRate(rate_kind="PAY", scope="TRIP", job_type=job, size_group=size, basis="FLAT", unit="PER_TRIP",
                       price=Decimal(price), valid_from=start))
    s.add(SurchargeRule(code="CHO", name="Chờ quá 2 giờ (mỗi giờ)", kind="WAIT", amount=Decimal(50000),
                        threshold_minutes=120, block_minutes=60, valid_from=start))
    s.add(SurchargeRule(code="DEM", name="Chạy đêm 22h-5h", kind="NIGHT", amount=Decimal(100000),
                        start_time="22:00", end_time="05:00", valid_from=start))
    for d in drivers:
        s.add(SalaryProfile(driver_id=d.id, valid_from=start, base_salary=Decimal(6000000), standard_days=26,
                            insurance_salary=Decimal(5000000)))
    s.commit()
