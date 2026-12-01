"""v0.3 – Kế hoạch & công việc: việc có hạn, nhắc việc, lặp lại; dòng thời gian các mốc sắp tới; cảnh báo HR."""

import calendar
from datetime import date, datetime, timedelta

from sqlalchemy import or_, select

from ..common.audit import audit
from ..common.errors import Conflict, Forbidden, NotFound, Unprocessable
from ..common.rbac import P, has_perm
from ..common.timeutil import BUSINESS_TZ, utcnow
from ..extensions import db
from ..models import (
    Container,
    Document,
    Employee,
    EmployeeContract,
    EmpStatus,
    Maintenance,
    Order,
    OrderStatus,
    PayrollPeriod,
    PeriodStatus,
    Role,
    Task,
    TaskStatus,
    Trip,
    TripStatus,
    User,
    UserStatus,
)
from . import notify_service as ns
from . import settings_service as cfg

CATEGORIES = {"GENERAL": "Chung", "DISPATCH": "Điều độ", "FLEET": "Đội xe", "HR": "Nhân sự", "PAYROLL": "Lương",
              "FINANCE": "Tài chính", "CUSTOMER": "Khách hàng"}
PRIORITY = {"LOW": "Thấp", "NORMAL": "Bình thường", "HIGH": "Cao"}
REPEAT = {"NONE": "Không lặp", "DAILY": "Hằng ngày", "WEEKLY": "Hằng tuần", "MONTHLY": "Hằng tháng"}


# ------------------------------------------------------------------ công việc

def _can_manage(user: User, t: Task) -> bool:
    return has_perm(user, P.TASK_MANAGE) or t.created_by == user.id


def _visible(user: User, t: Task) -> bool:
    return _can_manage(user, t) or t.assignee_id == user.id


def list_tasks(user: User, scope: str = "mine", status: str | None = None):
    stmt = select(Task)
    if scope == "all" and has_perm(user, P.TASK_MANAGE):
        pass
    elif scope == "created":
        stmt = stmt.where(Task.created_by == user.id)
    else:
        stmt = stmt.where(Task.assignee_id == user.id)
    if status == "active":
        stmt = stmt.where(Task.status.in_(TaskStatus.ACTIVE))
    elif status:
        stmt = stmt.where(Task.status == status)
    return stmt.order_by(Task.status.in_(TaskStatus.ACTIVE).desc(), Task.due_at)


def _parse_dt(v) -> datetime | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        dt = v
    else:
        try:
            dt = datetime.fromisoformat(str(v))
        except ValueError as exc:
            raise Unprocessable("Thời gian không hợp lệ") from exc
    return dt if dt.tzinfo else dt.replace(tzinfo=BUSINESS_TZ)


def save_task(user: User, data: dict, task_id: int | None = None) -> Task:
    t = db.session.get(Task, task_id) if task_id else Task(created_by=user.id)
    if task_id and not t:
        raise NotFound("Không tìm thấy công việc")
    if task_id and not _can_manage(user, t):
        raise Forbidden("Chỉ người giao việc / quản lý được sửa")
    if "title" in data:
        t.title = (data.get("title") or "").strip()[:200]
    if not t.title:
        raise Unprocessable("Nhập tên công việc", field_errors={"title": ["Bắt buộc"]})
    for k, choices in (("category", CATEGORIES), ("priority", PRIORITY), ("repeat", REPEAT)):
        if data.get(k):
            if data[k] not in choices:
                raise Unprocessable(f"{k} không hợp lệ")
            setattr(t, k, data[k])
    if "description" in data:
        t.description = data.get("description") or None
    if "due_at" in data or not task_id:
        due = _parse_dt(data.get("due_at"))
        if not due:
            raise Unprocessable("Nhập hạn hoàn thành", field_errors={"due_at": ["Bắt buộc"]})
        t.due_at = due
    if "start_at" in data:
        t.start_at = _parse_dt(data.get("start_at"))
    if data.get("remind_minutes") not in (None, ""):
        t.remind_minutes = max(int(data["remind_minutes"]), 0)
    elif not task_id:
        t.remind_minutes = int(cfg.get("task.default_remind_minutes"))
    if "assignee_id" in data:
        aid = int(data["assignee_id"]) if data.get("assignee_id") else None
        if aid and aid != user.id and not has_perm(user, P.TASK_MANAGE):
            raise Forbidden("Bạn chỉ được tạo việc cho chính mình")
        if aid and not db.session.get(User, aid):
            raise Unprocessable("Người phụ trách không tồn tại")
        if aid != t.assignee_id and aid and aid != user.id:
            ns.notify([aid], "task.assigned", f"Việc mới: {t.title}",
                      f"Hạn {t.due_at.astimezone(BUSINESS_TZ):%d/%m %H:%M}", "/admin/tasks")
        t.assignee_id = aid
    elif not task_id:
        t.assignee_id = user.id
    for k in ("ref_type", "ref_id"):
        if k in data:
            setattr(t, k, data[k] or None)
    if t.start_at and t.start_at > t.due_at:
        raise Unprocessable("Thời điểm bắt đầu phải trước hạn")
    db.session.add(t)
    db.session.flush()
    audit("task.save", "task", t.id, after={"title": t.title, "due_at": t.due_at.isoformat(),
                                             "assignee_id": t.assignee_id})
    db.session.commit()
    return t


def _next_due(t: Task) -> datetime | None:
    if t.repeat == "DAILY":
        return t.due_at + timedelta(days=1)
    if t.repeat == "WEEKLY":
        return t.due_at + timedelta(days=7)
    if t.repeat == "MONTHLY":
        local = t.due_at.astimezone(BUSINESS_TZ)
        y, m = (local.year + 1, 1) if local.month == 12 else (local.year, local.month + 1)
        day = min(local.day, calendar.monthrange(y, m)[1])
        return local.replace(year=y, month=m, day=day)
    return None


def set_status(user: User, task_id: int, status: str, note: str | None = None) -> Task:
    t = db.session.get(Task, task_id)
    if not t or not _visible(user, t):
        raise NotFound("Không tìm thấy công việc")
    if status not in TaskStatus.LABELS:
        raise Unprocessable("Trạng thái không hợp lệ")
    if status == TaskStatus.CANCELLED and not _can_manage(user, t):
        raise Forbidden("Chỉ người giao việc được hủy")
    if t.status in (TaskStatus.DONE, TaskStatus.CANCELLED):
        raise Conflict("Công việc đã đóng")
    t.status = status
    if note:
        t.result_note = note[:500]
    if status == TaskStatus.DONE:
        t.done_at, t.done_by = utcnow(), user.id
        if t.created_by and t.created_by != user.id:
            ns.notify([t.created_by], "task.done", f"Đã xong: {t.title}", note, "/admin/tasks")
    nxt = _next_due(t) if status in (TaskStatus.DONE, TaskStatus.CANCELLED) and status == TaskStatus.DONE else None
    if nxt:
        shift = nxt - t.due_at
        db.session.add(Task(title=t.title, description=t.description, category=t.category, priority=t.priority,
                            assignee_id=t.assignee_id, team_id=t.team_id, ref_type=t.ref_type, ref_id=t.ref_id,
                            start_at=t.start_at + shift if t.start_at else None, due_at=nxt,
                            remind_minutes=t.remind_minutes, repeat=t.repeat, created_by=t.created_by))
    audit("task.status", "task", t.id, after={"status": status})
    db.session.commit()
    return t


# ------------------------------------------------------------------ cảnh báo (chạy cùng run-alerts)

def _local(dt: datetime) -> str:
    return dt.astimezone(BUSINESS_TZ).strftime("%d/%m %H:%M")


def task_alerts() -> int:
    now, n = utcnow(), 0
    for t in db.session.scalars(select(Task).where(Task.status.in_(TaskStatus.ACTIVE),
                                                   Task.due_at <= now + timedelta(days=2))):
        key = f"task:{t.id}:{t.due_at.isoformat()}"
        who = [t.assignee_id or t.created_by]
        if t.due_at <= now:
            n += ns.notify(who + [t.created_by], "task.overdue", f"Quá hạn: {t.title}", f"Hạn {_local(t.due_at)}",
                           "/admin/tasks", dedup_key=key + ":overdue")
        elif t.due_at - timedelta(minutes=t.remind_minutes or 0) <= now:
            n += ns.notify(who, "task.due", f"Sắp đến hạn: {t.title}", f"Hạn {_local(t.due_at)}", "/admin/tasks",
                           dedup_key=key + ":due")
    return n


def _alert_steps() -> list[int]:
    try:
        return sorted({int(x) for x in cfg.get("hr.contract_alert_days")}, reverse=True)
    except (TypeError, ValueError):
        return [30, 15, 7, 0]


def _step(days_left: int) -> int | None:
    """Mốc nhắc nhỏ nhất mà days_left đã chạm tới (để mỗi mốc chỉ nhắc một lần)."""
    hit = [s for s in _alert_steps() if days_left <= s]
    return min(hit) if hit else None


def hr_alerts() -> int:
    today = datetime.now(BUSINESS_TZ).date()
    horizon = today + timedelta(days=max(_alert_steps() or [30]))
    hr = ns.role_users(Role.HR) or ns.role_users(Role.ADMIN)
    n = 0
    for c in db.session.scalars(select(EmployeeContract).join(Employee).where(
            EmployeeContract.end_date.is_not(None), EmployeeContract.end_date >= today - timedelta(days=3),
            EmployeeContract.end_date <= horizon, Employee.status.in_(EmpStatus.WORKING))):
        # đã có hợp đồng nối tiếp thì thôi
        if db.session.scalar(select(EmployeeContract.id).where(EmployeeContract.employee_id == c.employee_id,
                                                               EmployeeContract.start_date > c.end_date)):
            continue
        left = (c.end_date - today).days
        step = _step(left)
        if step is None:
            continue
        title = (f"Hợp đồng {c.employee.full_name} hết hạn {c.end_date:%d/%m/%Y}" if left >= 0
                 else f"Hợp đồng {c.employee.full_name} đã hết hạn {c.end_date:%d/%m/%Y}")
        n += ns.notify(hr, "hr.contract_expiry", title, f"Còn {left} ngày – gia hạn / ký mới hoặc làm thủ tục nghỉ",
                       f"/admin/hr/employees/{c.employee_id}", dedup_key=f"contract:{c.id}:{c.end_date}:{step}")
    for e in db.session.scalars(select(Employee).where(Employee.status == EmpStatus.PROBATION,
                                                       Employee.probation_end.is_not(None),
                                                       Employee.probation_end <= horizon)):
        left = (e.probation_end - today).days
        step = _step(left)
        if step is None:
            continue
        n += ns.notify(hr, "hr.probation_end", f"Hết thử việc: {e.full_name} ({e.probation_end:%d/%m/%Y})",
                       "Đánh giá và ký hợp đồng chính thức", f"/admin/hr/employees/{e.id}",
                       dedup_key=f"probation:{e.id}:{e.probation_end}:{step}")
    return n


def period_alerts() -> int:
    today = datetime.now(BUSINESS_TZ).date()
    days = int(cfg.get("payroll.period_end_alert_days"))
    n = 0
    for p in db.session.scalars(select(PayrollPeriod).where(PayrollPeriod.status != PeriodStatus.CLOSED,
                                                            PayrollPeriod.end_date <= today + timedelta(days=days + 1))):
        last = p.end_date - timedelta(days=1)
        left = (last - today).days
        who = ns.role_users(Role.ACCOUNTANT, Role.HR)
        if left >= 0:
            n += ns.notify(who, "period.ending", f"Kỳ lương {p.code} kết thúc {last:%d/%m}",
                           "Rà soát chuyến, ca, bảng công nhân viên trước khi tính lương", f"/admin/periods/{p.id}",
                           dedup_key=f"period:{p.id}:ending")
        elif left <= -5:
            n += ns.notify(who + ns.role_users(Role.CLOSER), "period.overdue", f"Kỳ {p.code} đã qua 5 ngày chưa chốt",
                           None, f"/admin/periods/{p.id}", dedup_key=f"period:{p.id}:late")
    return n


# ------------------------------------------------------------------ dòng thời gian kế hoạch

def timeline(user: User, days: int | None = None) -> dict:
    """Các mốc trong `days` ngày tới (và các mốc đã quá hạn chưa xử lý), gom theo ngày."""
    days = days or int(cfg.get("plan.horizon_days"))
    now = utcnow()
    today = datetime.now(BUSINESS_TZ).date()
    end_dt, end_d = now + timedelta(days=days), today + timedelta(days=days)
    items = []

    def add(when, kind, title, link, overdue=False, who=None):
        d = when.astimezone(BUSINESS_TZ) if isinstance(when, datetime) else when
        items.append({"at": d, "day": d.date() if isinstance(d, datetime) else d, "kind": kind, "title": title,
                      "link": link, "overdue": overdue, "who": who,
                      "time": d.strftime("%H:%M") if isinstance(d, datetime) else ""})

    if has_perm(user, P.DISPATCH) or has_perm(user, P.TRACK_VIEW):
        for t in db.session.scalars(select(Trip).where(
                Trip.status.in_([TripStatus.PLANNED, TripStatus.ASSIGNED, TripStatus.ACCEPTED]),
                Trip.planned_start.is_not(None), Trip.planned_start <= end_dt)):
            late = t.planned_start < now
            add(t.planned_start, "Chuyến", f"{t.code} – {('chưa giao' if t.status == TripStatus.PLANNED else 'chưa chạy')}",
                f"/admin/trips/{t.id}", late)
        for o in db.session.scalars(select(Order).where(Order.status.notin_([OrderStatus.DONE, OrderStatus.CANCELLED]))):
            link = f"/admin/orders/{o.id}"
            for attr, label in (("cutoff_si", "Cắt SI"), ("cutoff_cy", "Cắt máng (CY)")):
                v = getattr(o, attr)
                if v and now - timedelta(days=2) <= v <= end_dt:
                    add(v, "Đơn hàng", f"{label} {o.ref_no}", link, v < now)
            open_cont = db.session.scalar(select(Container.id).where(
                Container.order_id == o.id, Container.status.notin_(["DONE", "CANCELLED"])).limit(1))
            if open_cont:
                for attr, label in (("storage_deadline", "Hết hạn lưu bãi"), ("empty_return_deadline", "Hạn trả rỗng")):
                    v = getattr(o, attr)
                    if v and v <= end_d:
                        add(v, "Container", f"{label} – {o.ref_no}", link, v < today)
    if has_perm(user, P.FLEET_MANAGE):
        for d in db.session.scalars(select(Document).where(Document.expires_on.is_not(None),
                                                           Document.expires_on <= end_d,
                                                           Document.expires_on >= today - timedelta(days=30))):
            add(d.expires_on, "Giấy tờ", f"{d.doc_type} {d.number or ''} hết hạn", "/admin/r/documents",
                d.expires_on < today)
        for m in db.session.scalars(select(Maintenance).where(Maintenance.status == "OPEN")):
            add(m.opened_on, "Bảo trì", f"Đang sửa: {m.description}", "/admin/r/maintenances", False)
    if has_perm(user, P.HR_VIEW):
        for c in db.session.scalars(select(EmployeeContract).join(Employee).where(
                EmployeeContract.end_date.is_not(None), EmployeeContract.end_date <= end_d,
                EmployeeContract.end_date >= today - timedelta(days=15), Employee.status.in_(EmpStatus.WORKING))):
            add(c.end_date, "Hợp đồng", f"Hết hạn HĐ {c.employee.full_name}", f"/admin/hr/employees/{c.employee_id}",
                c.end_date < today)
        for e in db.session.scalars(select(Employee).where(Employee.status == EmpStatus.PROBATION,
                                                           Employee.probation_end.is_not(None),
                                                           Employee.probation_end <= end_d)):
            add(e.probation_end, "Thử việc", f"Hết thử việc {e.full_name}", f"/admin/hr/employees/{e.id}",
                e.probation_end < today)
    if has_perm(user, P.PERIOD_VIEW):
        for p in db.session.scalars(select(PayrollPeriod).where(PayrollPeriod.status != PeriodStatus.CLOSED,
                                                                PayrollPeriod.end_date <= end_d + timedelta(days=1))):
            last = p.end_date - timedelta(days=1)
            add(last, "Kỳ lương", f"Cuối kỳ {p.code} ({PeriodStatus.LABELS[p.status]})", f"/admin/periods/{p.id}",
                last < today)
    tq = select(Task).where(Task.status.in_(TaskStatus.ACTIVE), Task.due_at <= end_dt)
    if not has_perm(user, P.TASK_MANAGE):
        tq = tq.where(or_(Task.assignee_id == user.id, Task.created_by == user.id))
    for t in db.session.scalars(tq):
        add(t.due_at, "Công việc", t.title, "/admin/tasks", t.due_at < now,
            t.assignee.full_name if t.assignee else None)

    overdue = sorted([i for i in items if i["overdue"]], key=lambda i: (str(i["day"]), i["time"]))
    upcoming = sorted([i for i in items if not i["overdue"]], key=lambda i: (str(i["day"]), i["time"]))
    by_day: dict[date, list] = {}
    for i in upcoming:
        by_day.setdefault(i["day"], []).append(i)
    return {"overdue": overdue, "days": sorted(by_day.items()), "horizon": days, "today": today}


def assignable_users() -> list[User]:
    return db.session.scalars(select(User).where(User.status == UserStatus.ACTIVE, User.role != Role.DRIVER)
                              .order_by(User.full_name)).all()
