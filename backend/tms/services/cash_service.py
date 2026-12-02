"""M18 + M17-05: tạm ứng, chi phí, phiếu giải trừ, sổ công nợ tài xế, thưởng / phạt."""

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from ..common.audit import audit
from ..common.errors import Conflict, Forbidden, NotFound, Unprocessable
from ..common.rbac import P, current_driver, data_scope, has_perm, require_perm
from ..common.timeutil import business_date, utcnow
from ..extensions import db
from ..models import (
    Advance,
    AdvStatus,
    Container,
    Driver,
    Expense,
    ExpenseCategory,
    ExpStatus,
    LedgerEntry,
    PayItem,
    PeriodStatus,
    Role,
    Settlement,
    Trip,
    User,
)
from . import attachment_service, notify_service, period_service
from . import settings_service as cfg

Q2 = Decimal("0.01")


def _code(prefix: str, col) -> str:
    stamp = f"{prefix}{business_date():%y%m}"
    n = db.session.scalar(select(func.count()).where(col.like(f"{stamp}%"))) or 0
    return f"{stamp}{n + 1:04d}"


def _driver_for(user: User, driver_id: int | None) -> Driver:
    if has_perm(user, P.ATT_OWN):
        return current_driver(user)
    d = db.session.get(Driver, driver_id) if driver_id else None
    if not d or not data_scope(user).allows_driver(d):
        raise NotFound("Không tìm thấy tài xế")
    return d


# ------------------------------------------------------------------ sổ công nợ

def ledger_balance(driver_id: int) -> Decimal:
    return Decimal(db.session.scalar(select(func.coalesce(func.sum(LedgerEntry.amount), 0))
                                     .where(LedgerEntry.driver_id == driver_id)))


def _ledger(driver_id: int, kind: str, amount: Decimal, description: str, ref_type: str, ref_id: int,
            user: User | None, entry_date: date | None = None):
    db.session.add(LedgerEntry(driver_id=driver_id, entry_date=entry_date or business_date(), kind=kind,
                               amount=Decimal(amount).quantize(Q2), description=description[:255], ref_type=ref_type,
                               ref_id=ref_id, created_by=user.id if user else None))


def ledger_stmt(user: User, driver_id: int):
    d = _driver_for(user, driver_id)
    return select(LedgerEntry).where(LedgerEntry.driver_id == d.id).order_by(LedgerEntry.entry_date.desc(),
                                                                             LedgerEntry.id.desc())


def record_cash(user: User, driver_id: int, amount: Decimal, direction: str, note: str) -> LedgerEntry:
    """Thủ quỹ thu hoàn ứng (REFUND: tài xế trả lại tiền) hoặc chi bù (PAYOUT: công ty trả tài xế)."""
    require_perm(user, P.CASH)
    d = db.session.get(Driver, driver_id)
    if not d:
        raise NotFound("Không tìm thấy tài xế")
    amount = Decimal(amount)
    if amount <= 0:
        raise Unprocessable("Số tiền phải dương")
    if direction not in ("REFUND", "PAYOUT"):
        raise Unprocessable("direction = REFUND / PAYOUT")
    signed = -amount if direction == "REFUND" else amount
    kind = "CASH_REFUND" if direction == "REFUND" else "CASH_PAYOUT"
    _ledger(d.id, kind, signed, note or kind, "CASH", 0, user)
    audit("ledger.cash", "driver", d.id, after={"direction": direction, "amount": amount})
    db.session.commit()
    return db.session.scalar(select(LedgerEntry).where(LedgerEntry.driver_id == d.id)
                             .order_by(LedgerEntry.id.desc()).limit(1))


# ------------------------------------------------------------------ tạm ứng

def _approver_level(amount: Decimal) -> str:
    if amount <= cfg.get_decimal("advance.limit_lead"):
        return "LEAD"
    if amount <= cfg.get_decimal("advance.limit_manager"):
        return "MANAGER"
    return "TOP"


LEVEL_ROLES = {"LEAD": (Role.SHIFT_LEAD, Role.MANAGER, Role.CLOSER), "MANAGER": (Role.MANAGER, Role.CLOSER),
               "TOP": (Role.CLOSER,)}


def request_advance(user: User, amount: Decimal, purpose: str, reason: str | None = None, trip_id: int | None = None,
                    driver_id: int | None = None) -> Advance:
    d = _driver_for(user, driver_id)
    amount = Decimal(str(amount))
    if amount <= 0:
        raise Unprocessable("Số tiền phải dương", field_errors={"amount": ["> 0"]})
    if purpose not in ("TRIP_COST", "SALARY"):
        raise Unprocessable("Mục đích: TRIP_COST (chi phí chuyến) / SALARY (ứng lương)")
    if trip_id:
        t = db.session.get(Trip, trip_id)
        if not t or (t.driver_id != d.id):
            raise Unprocessable("Chuyến không thuộc tài xế", field_errors={"trip_id": ["Không hợp lệ"]})
    cap = cfg.get_decimal("advance.max_outstanding")
    if cap > 0 and purpose == "TRIP_COST":
        pending = Decimal(db.session.scalar(select(func.coalesce(func.sum(Advance.amount), 0)).where(
            Advance.driver_id == d.id, Advance.purpose == "TRIP_COST",
            Advance.status.in_([AdvStatus.REQUESTED, AdvStatus.APPROVED]))))
        if ledger_balance(d.id) + pending + amount > cap:
            raise Conflict(f"Vượt dư nợ tạm ứng tối đa {cap:,.0f} đ; cần giải trừ trước", code="ADVANCE_LIMIT")
    adv = Advance(code=_code("TU", Advance.code), driver_id=d.id, purpose=purpose, amount=amount, trip_id=trip_id,
                  reason=reason, status=AdvStatus.REQUESTED, created_by=user.id)
    db.session.add(adv)
    db.session.flush()
    level = _approver_level(amount)
    notify_service.notify(notify_service.team_staff(d.id, LEVEL_ROLES[level]), "advance.request",
                          f"{d.full_name} đề nghị tạm ứng {amount:,.0f} đ", reason, link=f"/admin/advances/{adv.id}")
    audit("advance.request", "advance", adv.id, after={"amount": amount, "purpose": purpose})
    db.session.commit()
    return adv


def decide_advance(user: User, adv_id: int, approve: bool, note: str | None = None) -> Advance:
    require_perm(user, P.ADV_APPROVE)
    adv = db.session.execute(select(Advance).where(Advance.id == adv_id).with_for_update()).scalar_one_or_none()
    if not adv or not data_scope(user).allows_driver(adv.driver):
        raise NotFound("Không tìm thấy đề nghị tạm ứng")
    if adv.status != AdvStatus.REQUESTED:
        raise Conflict("Đề nghị đã được xử lý", code="INVALID_STATE")
    if adv.created_by == user.id or adv.driver.user_id == user.id:
        raise Forbidden("Không tự duyệt đề nghị của mình")
    level = _approver_level(Decimal(adv.amount))
    if approve and user.role not in LEVEL_ROLES[level]:
        raise Forbidden(f"Số tiền vượt hạn mức duyệt của bạn (cần {', '.join(LEVEL_ROLES[level])})",
                        code="OVER_LIMIT")
    if not approve and not (note or "").strip():
        raise Unprocessable("Từ chối phải có lý do", field_errors={"note": ["Bắt buộc"]})
    adv.status = AdvStatus.APPROVED if approve else AdvStatus.REJECTED
    adv.approved_by, adv.approved_at, adv.decision_note = user.id, utcnow(), note
    notify_service.notify([adv.driver.user_id], "advance.decided",
                          f"Tạm ứng {adv.code} {'đã duyệt, chờ chi' if approve else 'bị từ chối'}", note)
    if approve:
        notify_service.notify(notify_service.role_users(Role.CASHIER), "advance.to_pay",
                              f"Chi tạm ứng {adv.code}: {adv.amount:,.0f} đ cho {adv.driver.full_name}",
                              link=f"/admin/advances/{adv.id}")
    audit("advance.decide", "advance", adv.id, after={"status": adv.status, "note": note})
    db.session.commit()
    return adv


def pay_advance(user: User, adv_id: int, method: str, ref: str | None = None) -> Advance:
    require_perm(user, P.CASH)
    adv = db.session.execute(select(Advance).where(Advance.id == adv_id).with_for_update()).scalar_one_or_none()
    if not adv:
        raise NotFound("Không tìm thấy tạm ứng")
    if adv.status != AdvStatus.APPROVED:
        raise Conflict("Chỉ chi tạm ứng đã duyệt", code="INVALID_STATE")
    if method not in ("CASH", "TRANSFER"):
        raise Unprocessable("Hình thức chi: CASH / TRANSFER")
    adv.status, adv.paid_by, adv.paid_at, adv.pay_method, adv.pay_ref = AdvStatus.PAID, user.id, utcnow(), method, ref
    if adv.purpose == "TRIP_COST":
        _ledger(adv.driver_id, "ADVANCE_PAID", Decimal(adv.amount), f"Tạm ứng {adv.code}", "ADVANCE", adv.id, user)
    else:
        period = period_service.get_or_create_period_for(business_date())
        if period.status == PeriodStatus.CLOSED:
            period = period_service.get_or_create_period_for(period.end_date)
        adv.deduct_period_id = period.id
        if period.calc_run:
            period_service.mark_dirty(period_service.lock_period(period.id, write=True), f"salary advance {adv.code}")
    notify_service.notify([adv.driver.user_id], "advance.paid", f"Đã chi tạm ứng {adv.code}: {adv.amount:,.0f} đ")
    audit("advance.pay", "advance", adv.id, after={"method": method, "ref": ref})
    db.session.commit()
    return adv


def cancel_advance(user: User, adv_id: int) -> Advance:
    adv = db.session.get(Advance, adv_id)
    if not adv or (adv.created_by != user.id and adv.driver.user_id != user.id):
        raise NotFound("Không tìm thấy tạm ứng")
    if adv.status != AdvStatus.REQUESTED:
        raise Conflict("Chỉ hủy được đề nghị chưa duyệt")
    adv.status = AdvStatus.CANCELLED
    db.session.commit()
    return adv


def advances_stmt(user: User, status: str | None = None, driver_id: int | None = None):
    if not (has_perm(user, P.ATT_OWN) or has_perm(user, P.ADV_APPROVE) or has_perm(user, P.CASH)
            or has_perm(user, P.SETTLEMENT) or has_perm(user, P.EXPENSE_VIEW)):
        raise Forbidden("Không có quyền")
    stmt = data_scope(user).apply(select(Advance), Advance.driver_id).order_by(Advance.id.desc())
    if status:
        stmt = stmt.where(Advance.status.in_(status.split(",")))
    if driver_id:
        stmt = stmt.where(Advance.driver_id == driver_id)
    return stmt


# ------------------------------------------------------------------ chi phí

def create_expense(user: User, category_id: int, spent_on: date, total: Decimal | None = None,
                   amount_before_vat: Decimal | None = None, vat_rate: Decimal = Decimal(0),
                   trip_id: int | None = None, container_id: int | None = None, invoice_no: str | None = None,
                   invoice_date: date | None = None, supplier_name: str | None = None,
                   supplier_tax_code: str | None = None, payment_source: str = "ADVANCE", note: str | None = None,
                   photo_ids: list[int] | None = None, driver_id: int | None = None) -> Expense:
    is_driver = has_perm(user, P.ATT_OWN)
    if not is_driver:
        require_perm(user, P.EXPENSE_REVIEW)
    d = _driver_for(user, driver_id) if (is_driver or driver_id) else None
    cat = db.session.get(ExpenseCategory, category_id)
    if not cat or not cat.active:
        raise Unprocessable("Loại chi phí không hợp lệ", field_errors={"category_id": ["Không hợp lệ"]})
    vat_rate = Decimal(str(vat_rate or 0))
    if amount_before_vat is not None:
        before = Decimal(str(amount_before_vat))
        vat = (before * vat_rate / 100).quantize(Q2)
        tot = before + vat
    elif total is not None:
        tot = Decimal(str(total))
        before = (tot / (1 + vat_rate / 100)).quantize(Q2)
        vat = tot - before
    else:
        raise Unprocessable("Nhập số tiền", field_errors={"total": ["Bắt buộc"]})
    if tot <= 0:
        raise Unprocessable("Số tiền phải dương", field_errors={"total": ["> 0"]})
    if cat.max_amount and tot > cat.max_amount:
        raise Unprocessable(f"Vượt mức tối đa {cat.max_amount:,.0f} đ của loại chi phí", code="OVER_MAX")
    if payment_source not in ("ADVANCE", "DRIVER_OWN", "COMPANY"):
        raise Unprocessable("Nguồn tiền không hợp lệ")
    if d is None and payment_source != "COMPANY":
        raise Unprocessable("Chi phí không gắn tài xế phải là công ty trả trực tiếp")
    trip = db.session.get(Trip, trip_id) if trip_id else None
    if trip_id and (not trip or (is_driver and trip.driver_id != d.id)):
        raise Unprocessable("Chuyến không hợp lệ", field_errors={"trip_id": ["Không hợp lệ"]})
    if trip and not container_id and len(trip.trip_containers) == 1:
        container_id = trip.trip_containers[0].container_id
    if container_id and not db.session.get(Container, container_id):
        raise Unprocessable("Container không hợp lệ")
    if trip and container_id and container_id not in {tc.container_id for tc in trip.trip_containers}:
        raise Unprocessable("Container không thuộc chuyến này", field_errors={"container_id": ["Không hợp lệ"]})
    if is_driver and cfg.get("expense.require_photo") and not photo_ids:
        raise Unprocessable("Chụp ảnh hóa đơn / biên lai", code="PHOTO_REQUIRED", field_errors={"photo_ids": ["Bắt buộc"]})
    if invoice_no and supplier_tax_code:
        dup = db.session.scalar(select(Expense.id).where(Expense.invoice_no == invoice_no.strip(),
                                                         Expense.supplier_tax_code == supplier_tax_code.strip(),
                                                         Expense.status != ExpStatus.REJECTED))
        if dup:
            raise Conflict(f"Hóa đơn {invoice_no} của NCC {supplier_tax_code} đã được kê khai (#{dup})",
                           code="INVOICE_DUPLICATE")
    e = Expense(driver_id=d.id if d else None, trip_id=trip_id, container_id=container_id, category_id=cat.id,
                spent_on=spent_on, amount_before_vat=before, vat_rate=vat_rate, vat_amount=vat, total=tot,
                invoice_no=(invoice_no or "").strip() or None, invoice_date=invoice_date, supplier_name=supplier_name,
                supplier_tax_code=(supplier_tax_code or "").strip() or None, payment_source=payment_source,
                note=note, created_by=user.id, vehicle_id=trip.vehicle_id if trip else None)
    if not is_driver:  # kế toán nhập thì coi như đã kiểm tra
        e.status, e.reviewed_by, e.reviewed_at = ExpStatus.APPROVED, user.id, utcnow()
    db.session.add(e)
    db.session.flush()
    attachment_service.claim(user, photo_ids, "EXPENSE", e.id)
    audit("expense.create", "expense", e.id, after={"total": tot, "category": cat.code})
    db.session.commit()
    return e


def review_expense(user: User, exp_id: int, approve: bool, note: str | None = None, **fix) -> Expense:
    require_perm(user, P.EXPENSE_REVIEW)
    e = db.session.get(Expense, exp_id)
    if not e:
        raise NotFound("Không tìm thấy chi phí")
    if e.status not in (ExpStatus.SUBMITTED, ExpStatus.APPROVED):
        raise Conflict("Chi phí đã giải trừ / từ chối", code="INVALID_STATE")
    for k in ("invoice_no", "invoice_date", "supplier_name", "supplier_tax_code"):
        if fix.get(k):
            setattr(e, k, fix[k])
    if approve and e.category.requires_invoice and not e.invoice_no:
        raise Unprocessable("Loại chi phí này bắt buộc số hóa đơn", field_errors={"invoice_no": ["Bắt buộc"]})
    if not approve and not (note or "").strip():
        raise Unprocessable("Nhập lý do không hợp lệ", field_errors={"note": ["Bắt buộc"]})
    e.status = ExpStatus.APPROVED if approve else ExpStatus.REJECTED
    e.review_note, e.reviewed_by, e.reviewed_at = note, user.id, utcnow()
    if e.driver_id and not approve:
        notify_service.notify([e.driver.user_id], "expense.rejected", f"Chi phí #{e.id} không hợp lệ", note)
    audit("expense.review", "expense", e.id, after={"status": e.status, "note": note})
    db.session.commit()
    return e


def expenses_stmt(user: User, status: str | None = None, driver_id: int | None = None, trip_id: int | None = None,
                  date_from: date | None = None, date_to: date | None = None):
    if not (has_perm(user, P.ATT_OWN) or has_perm(user, P.EXPENSE_VIEW)):
        raise Forbidden("Không có quyền")
    stmt = select(Expense).order_by(Expense.id.desc())
    scope = data_scope(user)
    if not scope.all:
        stmt = scope.apply(stmt, Expense.driver_id)
    for col, v in ((Expense.driver_id, driver_id), (Expense.trip_id, trip_id)):
        if v:
            stmt = stmt.where(col == v)
    if status:
        stmt = stmt.where(Expense.status.in_(status.split(",")))
    if date_from:
        stmt = stmt.where(Expense.spent_on >= date_from)
    if date_to:
        stmt = stmt.where(Expense.spent_on <= date_to)
    return stmt


# ------------------------------------------------------------------ giải trừ

def create_settlement(user: User, driver_id: int, expense_ids: list[int], resolution: str = "CARRY",
                      note: str | None = None) -> Settlement:
    require_perm(user, P.SETTLEMENT)
    d = db.session.execute(select(Driver).where(Driver.id == driver_id).with_for_update()).scalar_one_or_none()
    if not d:
        raise NotFound("Không tìm thấy tài xế")
    if resolution not in ("CARRY", "CASH", "PAYROLL"):
        raise Unprocessable("Cách xử lý chênh lệch: CARRY / CASH / PAYROLL")
    exps = [db.session.get(Expense, i) for i in expense_ids]
    if not exps or any(e is None for e in exps):
        raise Unprocessable("Chọn chi phí cần giải trừ", field_errors={"expense_ids": ["Bắt buộc"]})
    for e in exps:
        if e.driver_id != d.id or e.status != ExpStatus.APPROVED or e.payment_source == "COMPANY" or e.settlement_id:
            raise Conflict(f"Chi phí #{e.id} không giải trừ được (khác tài xế / chưa hợp lệ / đã giải trừ)",
                           code="INVALID_STATE")
    total = sum((Decimal(e.total) for e in exps), Decimal(0))
    before = ledger_balance(d.id)
    s = Settlement(code=_code("GT", Settlement.code), driver_id=d.id, settle_date=business_date(),
                   expense_total=total, balance_before=before, balance_after=before - total, resolution=resolution,
                   note=note, created_by=user.id)
    if resolution == "PAYROLL":
        period = period_service.get_or_create_period_for(business_date())
        if period.status == PeriodStatus.CLOSED:
            raise Conflict("Kỳ lương tháng này đã chốt; chọn CASH hoặc CARRY", code="PERIOD_CLOSED")
        s.payroll_period_id = period.id
    db.session.add(s)
    db.session.flush()
    for e in exps:
        e.status, e.settlement_id = ExpStatus.SETTLED, s.id
    _ledger(d.id, "EXPENSE_SETTLED", -total, f"Giải trừ {s.code} ({len(exps)} chi phí)", "SETTLEMENT", s.id, user)
    if s.payroll_period_id:
        p = period_service.get_period(s.payroll_period_id)
        if p.calc_run:
            period_service.mark_dirty(period_service.lock_period(p.id, write=True), f"settlement {s.code}")
    audit("settlement.create", "settlement", s.id, after={"total": total, "balance_after": s.balance_after,
                                                          "resolution": resolution})
    db.session.commit()
    return s


def settlements_stmt(user: User, driver_id: int | None = None):
    if not (has_perm(user, P.SETTLEMENT) or has_perm(user, P.CASH) or has_perm(user, P.ATT_OWN)
            or has_perm(user, P.EXPENSE_VIEW)):
        raise Forbidden("Không có quyền")
    stmt = data_scope(user).apply(select(Settlement), Settlement.driver_id).order_by(Settlement.id.desc())
    if driver_id:
        stmt = stmt.where(Settlement.driver_id == driver_id)
    return stmt


# ------------------------------------------------------------------ thưởng / phạt

def create_pay_item(user: User, driver_id: int, period_id: int, kind: str, amount: Decimal, reason: str,
                    taxable: bool = True, trip_id: int | None = None) -> PayItem:
    require_perm(user, P.PAYITEM_CREATE)
    d = db.session.get(Driver, driver_id)
    if not d or not data_scope(user).allows_driver(d):
        raise NotFound("Không tìm thấy tài xế")
    p = period_service.get_period(period_id)
    if p.status == PeriodStatus.CLOSED:
        raise Conflict("Kỳ đã chốt", code="PERIOD_CLOSED")
    if kind not in ("BONUS", "PENALTY", "ADD", "DEDUCT"):
        raise Unprocessable("Loại: BONUS / PENALTY / ADD / DEDUCT")
    amount = Decimal(str(amount))
    if amount <= 0 or not (reason or "").strip():
        raise Unprocessable("Số tiền > 0 và lý do bắt buộc")
    it = PayItem(driver_id=d.id, period_id=p.id, kind=kind, amount=amount, reason=reason, taxable=taxable,
                 trip_id=trip_id, created_by=user.id)
    db.session.add(it)
    db.session.flush()
    notify_service.notify(notify_service.team_staff(d.id, (Role.MANAGER, Role.CLOSER)), "payitem.request",
                          f"Duyệt {kind.lower()} {amount:,.0f} đ cho {d.full_name}", reason)
    audit("payitem.create", "pay_item", it.id, after={"kind": kind, "amount": amount})
    db.session.commit()
    return it


def decide_pay_item(user: User, item_id: int, approve: bool) -> PayItem:
    require_perm(user, P.PAYITEM_APPROVE)
    it = db.session.get(PayItem, item_id)
    if not it or not data_scope(user).allows_driver(it.driver):
        raise NotFound("Không tìm thấy khoản")
    if it.created_by == user.id:
        raise Forbidden("Người tạo không tự duyệt")
    if it.status != "PENDING":
        raise Conflict("Đã xử lý")
    p = period_service.lock_period(it.period_id, write=True)
    if p.status == PeriodStatus.CLOSED:
        raise Conflict("Kỳ đã chốt", code="PERIOD_CLOSED")
    it.status = "APPROVED" if approve else "REJECTED"
    it.decided_by, it.decided_at = user.id, utcnow()
    if approve:
        period_service.mark_dirty(p, f"pay item {it.id}")
    audit("payitem.decide", "pay_item", it.id, after={"status": it.status})
    db.session.commit()
    return it
