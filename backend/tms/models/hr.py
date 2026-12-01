"""v0.3 – Nhân sự (HRM): hồ sơ nhân viên, hợp đồng, người phụ thuộc, phụ cấp, bảng công, phiếu lương nhân viên;
Kế hoạch / công việc có hạn và nhắc việc."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Model, TimestampMixin, utcnow
from .catalog import MONEY

DAYS = Numeric(6, 2)


class Department(TimestampMixin, Model):
    __tablename__ = "departments"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(default=True)


class Position(TimestampMixin, Model):
    __tablename__ = "positions"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(default=True)


class EmpStatus:
    PROBATION = "PROBATION"
    ACTIVE = "ACTIVE"
    LEAVE = "LEAVE"  # nghỉ dài hạn, không lương
    TERMINATED = "TERMINATED"
    WORKING = (PROBATION, ACTIVE)
    LABELS = {PROBATION: "Thử việc", ACTIVE: "Chính thức", LEAVE: "Tạm nghỉ", TERMINATED: "Đã nghỉ việc"}


class Employee(TimestampMixin, Model):
    """Hồ sơ nhân sự. Tài xế có thêm hồ sơ tài xế (driver_id) cho nghiệp vụ điều độ."""

    __tablename__ = "employees"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    gender: Mapped[str | None] = mapped_column(String(1))  # M / F
    dob: Mapped[date | None] = mapped_column(Date)
    id_number: Mapped[str | None] = mapped_column(String(20))
    id_issued_on: Mapped[date | None] = mapped_column(Date)
    id_issued_by: Mapped[str | None] = mapped_column(String(120))
    tax_code: Mapped[str | None] = mapped_column(String(20))
    social_insurance_no: Mapped[str | None] = mapped_column(String(20))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(120))
    address: Mapped[str | None] = mapped_column(String(255))
    emergency_contact: Mapped[str | None] = mapped_column(String(255))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    position_id: Mapped[int | None] = mapped_column(ForeignKey("positions.id"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("drivers.id"), unique=True)
    hire_date: Mapped[date | None] = mapped_column(Date)
    probation_end: Mapped[date | None] = mapped_column(Date)
    termination_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default=EmpStatus.ACTIVE)
    insurance_enabled: Mapped[bool] = mapped_column(default=True)
    pit_resident: Mapped[bool] = mapped_column(default=True)  # cá nhân cư trú, hợp đồng >= 3 tháng: lũy tiến
    bank_name: Mapped[str | None] = mapped_column(String(120))
    bank_account: Mapped[str | None] = mapped_column(String(40))
    bank_holder: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(Text)

    department = relationship("Department")
    position = relationship("Position")
    driver = relationship("Driver")
    user = relationship("User")


class ContractKind:
    PROBATION = "PROBATION"
    FIXED = "FIXED"
    INDEFINITE = "INDEFINITE"
    SERVICE = "SERVICE"  # hợp đồng dịch vụ / khoán: khấu trừ thuế cố định
    LABELS = {PROBATION: "Thử việc", FIXED: "Xác định thời hạn", INDEFINITE: "Không xác định thời hạn",
              SERVICE: "Dịch vụ / khoán việc"}


class EmployeeContract(TimestampMixin, Model):
    __tablename__ = "employee_contracts"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    number: Mapped[str | None] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(12))
    signed_on: Mapped[date | None] = mapped_column(Date)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)  # bao gồm; None = không thời hạn
    base_salary: Mapped[Decimal] = mapped_column(MONEY, default=0)
    insurance_salary: Mapped[Decimal] = mapped_column(MONEY, default=0)  # 0 = lấy lương cơ bản
    standard_days: Mapped[Decimal | None] = mapped_column(DAYS)
    note: Mapped[str | None] = mapped_column(String(255))

    employee = relationship("Employee")


class EmployeeDependant(TimestampMixin, Model):
    """Người phụ thuộc đã đăng ký giảm trừ gia cảnh."""

    __tablename__ = "employee_dependants"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    full_name: Mapped[str] = mapped_column(String(120))
    relation: Mapped[str | None] = mapped_column(String(40))
    dob: Mapped[date | None] = mapped_column(Date)
    tax_code: Mapped[str | None] = mapped_column(String(20))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)

    employee = relationship("Employee")


class EmployeeAllowance(TimestampMixin, Model):
    __tablename__ = "employee_allowances"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    allowance_type_id: Mapped[int] = mapped_column(ForeignKey("allowance_types.id"))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)

    employee = relationship("Employee")
    allowance_type = relationship("AllowanceType")


class Timesheet(TimestampMixin, Model):
    """Bảng công tháng của nhân viên (không phải tài xế – tài xế tính công từ ca)."""

    __tablename__ = "timesheets"
    __table_args__ = (UniqueConstraint("period_id", "employee_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("payroll_periods.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    work_days: Mapped[Decimal] = mapped_column(DAYS, default=0)
    paid_leave_days: Mapped[Decimal] = mapped_column(DAYS, default=0)
    unpaid_leave_days: Mapped[Decimal] = mapped_column(DAYS, default=0)
    ot_normal_hours: Mapped[Decimal] = mapped_column(DAYS, default=0)
    ot_weekend_hours: Mapped[Decimal] = mapped_column(DAYS, default=0)
    ot_holiday_hours: Mapped[Decimal] = mapped_column(DAYS, default=0)
    note: Mapped[str | None] = mapped_column(String(255))
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    employee = relationship("Employee")


class HrPayItem(TimestampMixin, Model):
    """Thưởng / phạt / khoản cộng trừ của nhân viên trong kỳ – phải được duyệt bởi người khác người tạo."""

    __tablename__ = "hr_pay_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("payroll_periods.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # BONUS / PENALTY / ADD / DEDUCT
    amount: Mapped[Decimal] = mapped_column(MONEY)
    taxable: Mapped[bool] = mapped_column(default=True)
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(10), default="PENDING")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    employee = relationship("Employee")

    @property
    def signed_amount(self) -> Decimal:
        return self.amount if self.kind in ("BONUS", "ADD") else -self.amount


class HrPayslip(Model):
    """Phiếu lương nhân viên (khối văn phòng). Mỗi lần tính là một phiên bản, chỉ bản is_current có hiệu lực."""

    __tablename__ = "hr_payslips"
    __table_args__ = (UniqueConstraint("period_id", "employee_id", "calc_run"),
                      Index("ix_hr_payslip_current", "period_id", "is_current"))
    id: Mapped[int] = mapped_column(primary_key=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("payroll_periods.id"))
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    calc_run: Mapped[int] = mapped_column(Integer)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    is_final: Mapped[bool] = mapped_column(Boolean, default=False)
    work_days: Mapped[Decimal] = mapped_column(DAYS, default=0)
    gross: Mapped[Decimal] = mapped_column(MONEY, default=0)
    insurance_salary: Mapped[Decimal] = mapped_column(MONEY, default=0)
    employee_insurance: Mapped[Decimal] = mapped_column(MONEY, default=0)
    employer_insurance: Mapped[Decimal] = mapped_column(MONEY, default=0)
    taxable_income: Mapped[Decimal] = mapped_column(MONEY, default=0)
    pit: Mapped[Decimal] = mapped_column(MONEY, default=0)
    net: Mapped[Decimal] = mapped_column(MONEY, default=0)
    warnings: Mapped[list | None] = mapped_column(JSON)
    employee_code: Mapped[str] = mapped_column(String(30))
    employee_name: Mapped[str] = mapped_column(String(120))
    department_name: Mapped[str | None] = mapped_column(String(120))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    employee = relationship("Employee")
    period = relationship("PayrollPeriod")
    lines = relationship("HrPayslipLine", order_by="HrPayslipLine.seq", cascade="all, delete-orphan")


class HrPayslipLine(Model):
    __tablename__ = "hr_payslip_lines"
    __table_args__ = (UniqueConstraint("payslip_id", "seq"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    payslip_id: Mapped[int] = mapped_column(ForeignKey("hr_payslips.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    group: Mapped[str] = mapped_column(String(12))
    description: Mapped[str] = mapped_column(String(255))
    quantity: Mapped[Decimal | None] = mapped_column(DAYS)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    data: Mapped[dict | None] = mapped_column(JSON)


class TaskStatus:
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    CANCELLED = "CANCELLED"
    ACTIVE = (OPEN, IN_PROGRESS)
    LABELS = {OPEN: "Chưa làm", IN_PROGRESS: "Đang làm", DONE: "Xong", CANCELLED: "Hủy"}


class Task(TimestampMixin, Model):
    """Kế hoạch / công việc có hạn chót, người phụ trách, nhắc trước và lặp lại."""

    __tablename__ = "tasks"
    __table_args__ = (Index("ix_task_due", "status", "due_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(20), default="GENERAL")
    priority: Mapped[str] = mapped_column(String(6), default="NORMAL")  # LOW / NORMAL / HIGH
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"))
    ref_type: Mapped[str | None] = mapped_column(String(20))
    ref_id: Mapped[int | None] = mapped_column(Integer)
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    remind_minutes: Mapped[int] = mapped_column(Integer, default=60)
    repeat: Mapped[str] = mapped_column(String(8), default="NONE")  # NONE / DAILY / WEEKLY / MONTHLY
    status: Mapped[str] = mapped_column(String(12), default=TaskStatus.OPEN)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    result_note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    assignee = relationship("User", foreign_keys=[assignee_id])
