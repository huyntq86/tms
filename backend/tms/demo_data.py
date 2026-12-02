"""Dữ liệu demo để thử quy trình vận hành trên CSDL đang dùng — CHỈ THÊM MỚI, không sửa / xóa dữ liệu có sẵn.

- Danh mục, tài khoản, xe, tài xế demo đều có mã / tên đăng nhập tiền tố DEMO / demo_: chạy lại không tạo trùng.
- Bảng giá demo chỉ áp cho khách hàng demo (không ảnh hưởng giá / lương các chuyến thật).
- Mỗi lần chạy tạo thêm một bộ lệnh điều độ mới ở đủ các trạng thái để thử quy trình.
"""

from __future__ import annotations

import random
import struct
import zlib
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from .extensions import db
from .models import (
    Customer,
    Driver,
    ExpenseCategory,
    Location,
    Role,
    ShippingLine,
    Team,
    Trailer,
    TripRate,
    User,
    Vehicle,
    WorkingArea,
)

PASSWORD = "Demo@2026"

USERS = [  # (tên đăng nhập, họ tên, vai trò, thuộc đội demo)
    ("demo_dieudo", "Điều độ Demo", Role.DISPATCHER, True),
    ("demo_truongca", "Trưởng ca Demo", Role.SHIFT_LEAD, True),
    ("demo_quanly", "Quản lý Demo", Role.MANAGER, True),
    ("demo_ketoan", "Kế toán Demo", Role.ACCOUNTANT, False),
    ("demo_thuquy", "Thủ quỹ Demo", Role.CASHIER, False),
    ("demo_taixe1", "Lê Văn Demo Một", Role.DRIVER, False),
    ("demo_taixe2", "Phạm Văn Demo Hai", Role.DRIVER, False),
    ("demo_taixe3", "Hoàng Văn Demo Ba", Role.DRIVER, False),
]

AREAS = [("DEMO-CATLAI", "Demo · Cát Lái"), ("DEMO-BINHDUONG", "Demo · Bình Dương"),
         ("DEMO-DONGNAI", "Demo · Đồng Nai")]

LOCATIONS = [  # (mã, tên, loại, vùng, lat, lng, bán kính, cho check-in ca, khách)
    ("DEMO-CATLAI", "Demo · Cảng Cát Lái", "PORT", "DEMO-CATLAI", 10.7626, 106.7880, 1500, False, None),
    ("DEMO-ICDST", "Demo · ICD Sóng Thần", "DEPOT", "DEMO-BINHDUONG", 10.8962, 106.7406, 800, False, None),
    ("DEMO-DEPOTPL", "Demo · Depot Phước Long", "DEPOT", "DEMO-CATLAI", 10.8135, 106.7716, 600, False, None),
    ("DEMO-KHO-VSIP", "Demo · Kho KCN VSIP 1", "WAREHOUSE", "DEMO-BINHDUONG", 10.9300, 106.7150, 400, False,
     "DEMO-KH01"),
    ("DEMO-KHO-AMATA", "Demo · Kho KCN Amata", "WAREHOUSE", "DEMO-DONGNAI", 10.9530, 106.8820, 400, False,
     "DEMO-KH02"),
    ("DEMO-BAIXE", "Demo · Bãi xe", "YARD", "DEMO-CATLAI", 10.8000, 106.7500, 400, True, None),
]


def _png() -> bytes:
    """Ảnh PNG 8×8 hợp lệ làm ảnh chứng từ / EIR demo."""
    raw = b"".join(b"\x00" + b"\xcc\xdd\xee" * 8 for _ in range(8))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _cont_no() -> str:
    from .services.dispatch_service import valid_container_no

    while True:
        serial = f"{random.randint(0, 999999):06d}"
        for cd in range(10):
            no = f"DEMU{serial}{cd}"
            if valid_container_no(no):
                return no


def _get_or_add(model, key: dict, **values):
    obj = db.session.scalar(select(model).filter_by(**key))
    if obj is None:
        obj = model(**key, **values)
        db.session.add(obj)
        db.session.flush()
    return obj


def masters(echo) -> dict:
    """Danh mục, tài khoản, xe, tài xế demo (tạo nếu chưa có)."""
    from .services import fleet_service, user_service

    team = _get_or_add(Team, {"code": "DEMO"}, name="Đội demo")
    db.session.commit()
    users = {}
    for username, name, role, in_team in USERS:
        u = db.session.scalar(select(User).where(User.username == username))
        if u is None:
            u = user_service.create_user(username, PASSWORD, name, role, [team.id] if in_team else [])
            u.must_change_password = False
            db.session.commit()
            echo(f"  + tài khoản {username} ({role})")
        users[username] = u
    areas = {code: _get_or_add(WorkingArea, {"code": code}, name=name) for code, name in AREAS}
    customers = {
        "DEMO-KH01": _get_or_add(Customer, {"code": "DEMO-KH01"}, name="Demo · Công ty TNHH May mặc Sài Gòn",
                                 tax_code="0399999901"),
        "DEMO-KH02": _get_or_add(Customer, {"code": "DEMO-KH02"}, name="Demo · Công ty CP Gỗ Đồng Nai",
                                 tax_code="0399999902"),
    }
    lines = {code: _get_or_add(ShippingLine, {"code": code}, name=name)
             for code, name in [("MSK", "Maersk"), ("ONE", "Ocean Network Express"), ("CMA", "CMA CGM")]}
    locs = {}
    for code, name, kind, area, lat, lng, radius, checkin, cust in LOCATIONS:
        locs[code] = _get_or_add(Location, {"code": code}, name=name, kind=kind, area_id=areas[area].id, lat=lat,
                                 lng=lng, radius_m=radius, allow_checkin=checkin,
                                 customer_id=customers[cust].id if cust else None)
    db.session.commit()

    vehicles, trailers, drivers = [], [], []
    for i in range(1, 4):
        plate = f"51C-900.0{i}"
        v = db.session.scalar(select(Vehicle).where(Vehicle.license_plate == plate))
        if v is None:
            v = fleet_service.create_vehicle(plate, "Đầu kéo (demo)")
        vehicles.append(v)
        trailers.append(_get_or_add(Trailer, {"plate_normalized": f"51R90000{i}"}, plate=f"51R-900.0{i}",
                                    trailer_type="Sàn 40' (demo)"))
    db.session.commit()
    start = date(date.today().year, 1, 1)
    for i in range(1, 4):
        code = f"DEMO0{i}"
        d = db.session.scalar(select(Driver).where(Driver.driver_code == code))
        if d is None:
            u = users[f"demo_taixe{i}"]
            d = fleet_service.create_driver(code, u.full_name, f"09990000{i:02d}", team.id, u.id)
            fleet_service.create_assignment(d.id, vehicles[i - 1].id, start)
            echo(f"  + tài xế {code} · {u.full_name} · xe {vehicles[i - 1].license_plate}")
        drivers.append(d)
    db.session.commit()

    # Bảng giá chỉ cho khách demo: không đụng giá / lương các chuyến thật
    if not db.session.scalar(select(TripRate.id).where(TripRate.customer_id == customers["DEMO-KH01"].id)):
        for cust in customers.values():
            for kind, km_from, km_to, price in [("REVENUE", 0, 50, 2500000), ("REVENUE", 50, 150, 3800000),
                                                ("PAY", None, None, 650000)]:
                db.session.add(TripRate(rate_kind=kind, scope="TRIP", job_type="ANY", basis="FLAT", unit="PER_TRIP",
                                        km_from=km_from, km_to=km_to, customer_id=cust.id, price=Decimal(price),
                                        valid_from=start, note="Giá demo"))
        db.session.commit()
        echo("  + bảng giá demo (chỉ áp cho khách demo): bán 2,5 tr (<50 km) / 3,8 tr (50–150 km), trả TX 650.000")
    return {"team": team, "users": users, "customers": customers, "lines": lines, "locs": locs,
            "vehicles": vehicles, "trailers": trailers, "drivers": drivers}


def operations(m: dict, echo) -> dict:
    """Một bộ lệnh điều độ ở đủ trạng thái: đã duyệt (có chi phí, phiếu giải trừ), đang chạy, chờ nhận, chưa giao."""
    from .services import attachment_service, cash_service, dispatch_service, shift_service
    from .services.dispatch_service import open_shift

    u = m["users"]
    locs, drivers = m["locs"], m["drivers"]
    tag = date.today().strftime("%d%m") + f"{random.randint(0, 9999):04d}"
    png = _png()

    def photo(user):
        return attachment_service.save(user, png, "demo.png").id

    # tài xế demo check-in ca tại bãi xe demo
    yard = locs["DEMO-BAIXE"]
    for i, d in enumerate(drivers):
        if open_shift(d.id) is None:
            user = u[f"demo_taixe{i + 1}"]
            shift_service.check_in(user, m["vehicles"][i].id, m["trailers"][i].id, lat=yard.lat, lng=yard.lng,
                                   accuracy_m=10, consent=True, photo_ids=[photo(user)], note="Ca demo")
    echo("  + 3 tài xế demo đã check-in ca tại Demo · Bãi xe")

    def quick(kind, ref, cust, conts, a, b, c, driver=None, per_container=True):
        return dispatch_service.quick_dispatch(
            u["demo_dieudo"], kind, ref, m["customers"][cust].id, conts, shipping_line_id=m["lines"]["MSK"].id,
            vessel="DEMO VOYAGE 2601", loc_a_id=locs[a].id, loc_b_id=locs[b].id, loc_c_id=locs[c].id,
            planned_start=None, per_container=per_container, driver_id=driver.id if driver else None,
            note="Lệnh demo")

    def run_legs(trip, user, upto=None):
        trip = dispatch_service.respond(user, trip.id, True)
        for lg in list(trip.legs)[:upto]:
            loc = lg.location
            for action in ("ARRIVE", "DONE"):
                trip = dispatch_service.milestone(
                    user, trip.id, lg.id, action, lat=loc.lat if loc else None, lng=loc.lng if loc else None,
                    accuracy_m=10, photo_ids=[photo(user)] if action == "DONE" else None)
        return trip

    out = {}
    # 1) Xuất đã hoàn thành và được duyệt, có chi phí và phiếu đề nghị giải trừ chờ kế toán
    r = quick("EXPORT", f"DEMO-BK{tag}", "DEMO-KH01", [{"size_type": "40HC", "container_no": _cont_no(),
                                                         "weight_kg": 21000}],
              "DEMO-DEPOTPL", "DEMO-KHO-VSIP", "DEMO-CATLAI", drivers[0])
    t1 = r["trips"][0]
    run_legs(t1, u["demo_taixe1"])
    dispatch_service.approve_trip(u["demo_truongca"], t1.id)
    adv = cash_service.request_advance(u["demo_taixe1"], Decimal(2000000), "TRIP_COST", "Ứng phí nâng hạ (demo)",
                                       trip_id=t1.id)
    cash_service.decide_advance(u["demo_quanly"], adv.id, True, "Duyệt demo")
    cash_service.pay_advance(u["demo_thuquy"], adv.id, "CASH")
    cats = {c.code: c.id for c in db.session.scalars(select(ExpenseCategory))}
    today = date.today()
    e1 = cash_service.create_expense(u["demo_taixe1"], cats["NANG"], today, total=Decimal(550000), vat_rate=Decimal(10),
                                     trip_id=t1.id, invoice_no=f"DM{tag}1", invoice_date=today,
                                     supplier_name="Depot Phước Long", supplier_tax_code="0300000099",
                                     photo_ids=[photo(u["demo_taixe1"])], has_invoice=True)
    e2 = cash_service.create_expense(u["demo_taixe1"], cats["HA"], today, total=Decimal(600000), vat_rate=Decimal(8),
                                     trip_id=t1.id, invoice_no=f"DM{tag}2", invoice_date=today,
                                     supplier_name="Cảng Cát Lái", supplier_tax_code="0300000098",
                                     photo_ids=[photo(u["demo_taixe1"])], has_invoice=True)
    e3 = cash_service.create_expense(u["demo_taixe1"], cats["CATMANG"], today, total=Decimal(150000), trip_id=t1.id,
                                     note="Phí cắt máng tại cảng, không xuất hóa đơn (demo)", has_invoice=False)
    cash_service.mgr_decide_expense(u["demo_quanly"], e3.id, True, "Đồng ý (demo)")
    cash_service.review_expense(u["demo_ketoan"], e1.id, True)
    req = cash_service.create_request(u["demo_taixe1"], trip_id=t1.id, note="Giải trừ chuyến demo",
                                      photo_ids=[photo(u["demo_taixe1"])])
    out["approved"] = t1.code
    echo(f"  + {t1.code}: XUẤT đã chạy xong và được duyệt; tạm ứng 2 tr; 3 khoản chi phí; phiếu {req.code} chờ kế toán")
    _ = e2

    # 2) Nhập đang chạy: đã lấy hàng ở cảng, chưa rút hàng
    r = quick("IMPORT", f"DEMO-BL{tag}", "DEMO-KH02", [{"size_type": "20DC", "container_no": _cont_no(),
                                                         "weight_kg": 18000}],
              "DEMO-CATLAI", "DEMO-KHO-AMATA", "DEMO-ICDST", drivers[1])
    t2 = run_legs(r["trips"][0], u["demo_taixe2"], upto=1)
    cash_service.create_expense(u["demo_taixe2"], cats["KIEMHOA"], today, total=Decimal(300000), trip_id=t2.id,
                                note="Bồi dưỡng kiểm hóa (demo)", has_invoice=False,
                                photo_ids=[photo(u["demo_taixe2"])])
    out["running"] = t2.code
    echo(f"  + {t2.code}: NHẬP đang chạy (đã lấy hàng); 1 khoản ngoài hóa đơn chờ quản lý duyệt")

    # 3) Xuất 2 cont: 1 chuyến đã giao chờ tài xế nhận, 1 chuyến chưa giao
    r = quick("EXPORT", f"DEMO-BK{tag}B", "DEMO-KH01", [{"size_type": "20DC", "qty": 2, "weight_kg": 15000}],
              "DEMO-ICDST", "DEMO-KHO-VSIP", "DEMO-CATLAI")
    t3, t4 = r["trips"]
    dispatch_service.assign(u["demo_dieudo"], t3.id, drivers[2].id)
    out["assigned"], out["planned"] = t3.code, t4.code
    echo(f"  + {t3.code}: XUẤT đã giao demo_taixe3, chờ nhận lệnh; {t4.code}: chưa giao tài xế")
    return out


def create_demo(echo=print) -> dict:
    echo("Tạo dữ liệu demo (chỉ thêm mới, giữ nguyên dữ liệu đang có)…")
    m = masters(echo)
    out = operations(m, echo)
    echo(f"Xong. Mật khẩu mọi tài khoản demo_*: {PASSWORD}")
    return out
