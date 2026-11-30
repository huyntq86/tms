"""M09: báo cáo công, xuất Excel bảng lương, nhập danh mục từ Excel."""

import io
from datetime import date
from decimal import Decimal

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import func, select

from ..common.audit import audit
from ..common.errors import Forbidden, Unprocessable
from ..common.rbac import P, data_scope, has_perm
from ..common.timeutil import utcnow
from ..extensions import db
from ..models import Attendance, AttendanceDetail, AttStatus, Driver, Payroll, PeriodStatus, User, Vehicle
from . import fleet_service, period_service

GROUPS = {
    "day": [Attendance.work_date],
    "month": [func.to_char(Attendance.work_date, "YYYY-MM").label("month")],
    "driver": [Driver.driver_code, Driver.full_name],
    "work_type": [AttendanceDetail.work_type_code, AttendanceDetail.work_type_name, AttendanceDetail.unit],
    "area": [AttendanceDetail.area_code, AttendanceDetail.area_name],
}


def attendance_report(user: User, date_from: date, date_to: date, group_by: str = "day",
                      driver_id: int | None = None, area_id: int | None = None, work_type_id: int | None = None,
                      statuses: list[str] | None = None) -> dict:
    if not has_perm(user, P.REPORT_VIEW):
        raise Forbidden("Không có quyền xem báo cáo")
    keys = [g.strip() for g in group_by.split(",") if g.strip()]
    if not keys or any(k not in GROUPS for k in keys):
        raise Unprocessable(f"group_by hợp lệ: {', '.join(GROUPS)}")
    if date_to < date_from or (date_to - date_from).days > 366:
        raise Unprocessable("Khoảng ngày không hợp lệ (tối đa 1 năm)")
    statuses = statuses or [AttStatus.APPROVED, AttStatus.LOCKED]
    cols = [c for k in keys for c in GROUPS[k]]
    # Không cộng lẫn đơn vị khác nhau: luôn nhóm thêm theo đơn vị
    if "work_type" not in keys:
        cols.append(AttendanceDetail.unit)
    stmt = (
        select(*cols, func.count(func.distinct(Attendance.id)), func.sum(AttendanceDetail.quantity),
               func.sum(AttendanceDetail.amount))
        .select_from(AttendanceDetail)
        .join(Attendance, Attendance.id == AttendanceDetail.attendance_id)
        .join(Driver, Driver.id == Attendance.driver_id)
        .where(Attendance.work_date >= date_from, Attendance.work_date <= date_to,
               Attendance.status.in_(statuses))
        .group_by(*cols)
        .order_by(*cols)
    )
    stmt = data_scope(user).apply(stmt, Attendance.driver_id)
    if driver_id:
        stmt = stmt.where(Attendance.driver_id == driver_id)
    if area_id:
        stmt = stmt.where(AttendanceDetail.area_id == area_id)
    if work_type_id:
        stmt = stmt.where(AttendanceDetail.work_type_id == work_type_id)
    names = [c.key for c in cols]
    rows = []
    total_amount = Decimal(0)
    for r in db.session.execute(stmt).all():
        *grp, n_att, qty, amount = r
        rec = {names[i]: (v.isoformat() if isinstance(v, date) else v) for i, v in enumerate(grp)}
        rec.update({"attendance_count": n_att, "quantity": int(qty or 0), "amount": str(amount or 0)})
        total_amount += Decimal(amount or 0)
        rows.append(rec)
    return {"group_by": keys, "columns": names + ["attendance_count", "quantity", "amount"], "rows": rows,
            "total_amount": str(total_amount), "date_from": date_from.isoformat(), "date_to": date_to.isoformat()}


# ---------- Excel helpers ----------

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(bold=True, color="FFFFFF")
MONEY_FMT = "#,##0"


def _write_table(ws, start_row: int, headers: list[str], rows: list[list], money_cols: set[int] = frozenset()):
    for i, h in enumerate(headers, 1):
        c = ws.cell(row=start_row, column=i, value=h)
        c.fill, c.font = HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for r_i, row in enumerate(rows, start_row + 1):
        for c_i, v in enumerate(row, 1):
            cell = ws.cell(row=r_i, column=c_i, value=float(v) if isinstance(v, Decimal) else v)
            if c_i in money_cols:
                cell.number_format = MONEY_FMT
    for i, h in enumerate(headers, 1):
        width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows if r[i - 1] is not None]) + 2
        ws.column_dimensions[get_column_letter(i)].width = min(max(width, 10), 40)
    ws.freeze_panes = ws.cell(row=start_row + 1, column=1)


def export_period_xlsx(user: User, period_id: int) -> tuple[bytes, str]:
    if not has_perm(user, P.REPORT_EXPORT):
        raise Forbidden("Không có quyền xuất dữ liệu")
    period = period_service.get_period(period_id)
    payrolls = db.session.scalars(
        select(Payroll).where(Payroll.period_id == period.id, Payroll.is_current.is_(True)).order_by(Payroll.driver_code)
    ).all()
    final = period.status == PeriodStatus.CLOSED
    wb = Workbook()
    ws = wb.active
    ws.title = "TongHop"
    ws["A1"] = f"BẢNG TIỀN CÔNG TÀI XẾ KỲ {period.month:02d}/{period.year}"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = "ĐÃ CHỐT" if final else "TẠM TÍNH - CHƯA CHỐT"
    ws["A2"].font = Font(bold=True, color="006100" if final else "C00000")
    ws["A3"] = f"Lần tính: {period.calc_run} • Xuất lúc: {utcnow().isoformat(timespec='seconds')}"
    rows, total_qty, total_work, total_adj, total = [], 0, Decimal(0), Decimal(0), Decimal(0)
    for i, p in enumerate(payrolls, 1):
        rows.append([i, p.driver_code, p.driver_name, p.working_days, p.total_quantity, p.work_amount,
                     p.adjustment_amount, p.total_amount])
        total_qty += p.total_quantity
        total_work += p.work_amount
        total_adj += p.adjustment_amount
        total += p.total_amount
    rows.append([None, "TỔNG", None, None, total_qty, total_work, total_adj, total])
    _write_table(ws, 5, ["STT", "Mã TX", "Họ tên", "Số ngày làm", "Sản lượng", "Tiền công", "Điều chỉnh",
                         "Tổng tiền (VND)"], rows, money_cols={6, 7, 8})
    for c in ws[5 + len(rows)]:
        c.font = Font(bold=True)

    ws2 = wb.create_sheet("ChiTiet")
    drows = []
    for p in payrolls:
        for d in p.details:
            drows.append([p.driver_code, p.driver_name, d.work_date, d.plate, d.work_type_code, d.work_type_name,
                          d.unit, d.area_code, d.area_name, d.quantity, d.unit_price, d.amount, d.source_detail_id])
    drows.append(["TỔNG", None, None, None, None, None, None, None, None,
                  sum(r[9] for r in drows), None, sum((r[11] for r in drows), Decimal(0)), None])
    _write_table(ws2, 1, ["Mã TX", "Họ tên", "Ngày", "Biển số", "Mã loại", "Loại công", "Đơn vị", "Mã KV",
                          "Khu vực", "Số lượng", "Đơn giá", "Thành tiền", "ID nguồn"], drows, money_cols={11, 12})
    for row in ws2.iter_rows(min_row=2, min_col=3, max_col=3):
        for c in row:
            c.number_format = "DD/MM/YYYY"

    buf = io.BytesIO()
    wb.save(buf)
    audit("period.export", "payroll_period", period.id, after={"rows": len(payrolls), "total": total})
    db.session.commit()
    return buf.getvalue(), f"bang_luong_{period.code}{'' if final else '_tam_tinh'}.xlsx"


def report_to_xlsx(report: dict) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "BaoCao"
    rows = [[r.get(c) for c in report["columns"]] for r in report["rows"]]
    _write_table(ws, 1, report["columns"], rows)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------- Import ----------

IMPORT_SPECS = {
    "work_types": {"columns": ["code", "name", "unit"], "required": ["code", "name"]},
    "areas": {"columns": ["code", "name"], "required": ["code", "name"]},
    "vehicles": {"columns": ["license_plate", "vehicle_type"], "required": ["license_plate"]},
    "drivers": {"columns": ["driver_code", "full_name", "phone"], "required": ["driver_code", "full_name"]},
}


def import_catalog(user: User, entity: str, file_bytes: bytes, commit: bool) -> dict:
    """Preview lỗi từng dòng; chỉ ghi khi toàn bộ hợp lệ; không nhập trùng (M09-03)."""
    if not has_perm(user, P.IMPORT):
        raise Forbidden("Không có quyền nhập dữ liệu")
    spec = IMPORT_SPECS.get(entity)
    if not spec:
        raise Unprocessable(f"Loại dữ liệu hợp lệ: {', '.join(IMPORT_SPECS)}")
    try:
        wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    except Exception as exc:
        raise Unprocessable("File Excel không hợp lệ") from exc
    ws = wb.active
    it = ws.iter_rows(values_only=True)
    header = [str(h).strip().lower() if h is not None else "" for h in next(it, [])]
    missing_cols = [c for c in spec["required"] if c not in header]
    if missing_cols:
        raise Unprocessable(f"Thiếu cột: {', '.join(missing_cols)}", field_errors={"file": missing_cols})
    idx = {c: header.index(c) for c in spec["columns"] if c in header}

    seen: set[str] = set()
    preview = []
    for line_no, raw in enumerate(it, start=2):
        if raw is None or all(v is None or str(v).strip() == "" for v in raw):
            continue
        rec = {c: (str(raw[i]).strip() if i < len(raw) and raw[i] is not None else None) for c, i in idx.items()}
        errors = [f"Thiếu {c}" for c in spec["required"] if not rec.get(c)]
        key = _import_key(entity, rec)
        if key:
            if key in seen:
                errors.append("Trùng trong file")
            elif _exists(entity, key):
                errors.append("Đã tồn tại trong hệ thống")
            seen.add(key)
        if entity == "vehicles" and rec.get("license_plate") and len(fleet_service.normalize_plate(rec["license_plate"])) < 5:
            errors.append("Biển số không hợp lệ")
        preview.append({"row": line_no, "data": rec, "errors": errors})
    if len(preview) > 5000:
        raise Unprocessable("Tối đa 5000 dòng mỗi lần nhập")

    error_rows = [p for p in preview if p["errors"]]
    result = {"entity": entity, "total": len(preview), "errors": len(error_rows), "rows": preview,
              "committed": False}
    if commit:
        if error_rows:
            raise Unprocessable("File còn lỗi, chưa nhập dữ liệu", code="IMPORT_HAS_ERRORS", extra={"result": result})
        _commit_import(entity, [p["data"] for p in preview])
        audit("import." + entity, entity, None, after={"count": len(preview)})
        db.session.commit()
        result["committed"] = True
    return result


def _import_key(entity, rec):
    if entity in ("work_types", "areas"):
        return (rec.get("code") or "").upper() or None
    if entity == "drivers":
        return (rec.get("driver_code") or "").upper() or None
    if entity == "vehicles":
        return fleet_service.normalize_plate(rec.get("license_plate") or "") or None
    return None


def _exists(entity, key) -> bool:
    from ..models import WorkingArea, WorkType

    model_col = {
        "work_types": WorkType.code, "areas": WorkingArea.code,
        "drivers": Driver.driver_code, "vehicles": Vehicle.plate_normalized,
    }[entity]
    return db.session.scalar(select(func.count()).where(model_col == key)) > 0


def _commit_import(entity, rows):
    from ..models import WorkingArea, WorkType

    for r in rows:
        if entity == "work_types":
            db.session.add(WorkType(code=r["code"].upper(), name=r["name"], unit=r.get("unit") or "container"))
        elif entity == "areas":
            db.session.add(WorkingArea(code=r["code"].upper(), name=r["name"]))
        elif entity == "drivers":
            db.session.add(Driver(driver_code=r["driver_code"].upper(), full_name=r["full_name"], phone=r.get("phone")))
        elif entity == "vehicles":
            db.session.add(Vehicle(license_plate=r["license_plate"].upper(),
                                   plate_normalized=fleet_service.normalize_plate(r["license_plate"]),
                                   vehicle_type=r.get("vehicle_type")))
    db.session.flush()

