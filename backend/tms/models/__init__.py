from .attendance import Attendance, AttendanceApproval, AttendanceDetail, AttStatus, VehicleChangeLog
from .auth import AuthSession, ManagerScope, RefreshToken, Role, RolePermission, Team, User, UserStatus
from .catalog import PricingRule, WorkingArea, WorkType
from .fleet import Driver, DriverStatus, Vehicle, VehicleAssignment
from .hr import (  # noqa: E402
    ContractKind,
    Department,
    Employee,
    EmployeeAllowance,
    EmployeeContract,
    EmployeeDependant,
    EmpStatus,
    HrPayItem,
    HrPayslip,
    HrPayslipLine,
    Position,
    Task,
    TaskStatus,
    Timesheet,
)
from .master import (  # noqa: E402
    AllowanceType,
    Attachment,
    Customer,
    DocType,
    Document,
    DutyShift,
    ExpenseCategory,
    Location,
    LocKind,
    Maintenance,
    Notification,
    Partner,
    PushDevice,
    Setting,
    ShippingLine,
    Trailer,
)
from .money import (  # noqa: E402
    Advance,
    AdvStatus,
    DriverAllowance,
    Expense,
    ExpStatus,
    LedgerEntry,
    MgrStatus,
    PayItem,
    PayrollLine,
    RateBasis,
    RateUnit,
    ReqStatus,
    SalaryProfile,
    Settlement,
    SettlementRequest,
    SurchargeKind,
    SurchargeRule,
    TripPayLine,
    TripRate,
)
from .ops import (  # noqa: E402
    Container,
    DriverShift,
    LeaveRequest,
    LegStatus,
    LegType,
    LocationPing,
    Order,
    OrderKind,
    OrderStatus,
    ShiftStatus,
    Trip,
    TripContainer,
    TripEvent,
    TripLeg,
    TripStatus,
)
from .payroll import AdjStatus, Payroll, PayrollAdjustment, PayrollDetail, PayrollPeriod, PeriodStatus
from .sales import QuoteRequest, QuoteStatus
from .system import AuditLog, IdempotencyKey

__all__ = [
    "ContractKind", "Department", "Employee", "EmployeeAllowance", "EmployeeContract", "EmployeeDependant",
    "EmpStatus", "HrPayItem", "HrPayslip", "HrPayslipLine", "Position", "Task", "TaskStatus", "Timesheet",
    "AdjStatus", "Attendance", "AttendanceApproval", "AttendanceDetail", "AttStatus", "AuditLog",
    "AuthSession", "Driver", "DriverStatus", "IdempotencyKey", "ManagerScope", "Payroll",
    "PayrollAdjustment", "PayrollDetail", "PayrollPeriod", "PeriodStatus", "PricingRule",
    "RefreshToken", "Role", "RolePermission", "Team", "User", "UserStatus", "Vehicle", "VehicleAssignment",
    "VehicleChangeLog", "WorkingArea", "WorkType",
    "AllowanceType", "Attachment", "Customer", "DocType", "Document", "DutyShift", "ExpenseCategory", "LocKind",
    "Location", "Maintenance", "Notification", "PushDevice", "Partner", "Setting", "ShippingLine", "Trailer",
    "Container", "DriverShift", "LeaveRequest", "LegStatus", "LegType", "LocationPing", "Order", "OrderKind",
    "OrderStatus", "ShiftStatus", "Trip", "TripContainer", "TripEvent", "TripLeg", "TripStatus",
    "AdvStatus", "Advance", "DriverAllowance", "ExpStatus", "Expense", "LedgerEntry", "PayItem", "PayrollLine",
    "RateBasis", "RateUnit", "SalaryProfile", "Settlement", "SurchargeKind", "SurchargeRule", "TripPayLine",
    "TripRate", "MgrStatus", "ReqStatus", "SettlementRequest", "QuoteRequest", "QuoteStatus",
]


# Chỉ mục cho danh sách / bộ lọc hay dùng (migration 0009 tạo cho CSDL đang chạy)
from sqlalchemy import Index as _Index  # noqa: E402

from .hr import HrPayslip as _HrPayslip  # noqa: E402
from .hr import Timesheet as _Timesheet
from .payroll import Payroll as _Payroll  # noqa: E402
from .payroll import PayrollAdjustment as _PayrollAdjustment

_LIST_INDEXES = [
    _Index("ix_trips_status", Trip.status),
    _Index("ix_trips_vehicle", Trip.vehicle_id),
    _Index("ix_trips_trailer", Trip.trailer_id),
    _Index("ix_trips_partner", Trip.partner_id),
    _Index("ix_trip_legs_driver", TripLeg.driver_id),
    _Index("ix_trip_events_leg", TripEvent.leg_id),
    _Index("ix_containers_status", Container.status),
    _Index("ix_advances_trip", Advance.trip_id),
    _Index("ix_pay_items_trip", PayItem.trip_id),
    _Index("ix_pay_items_status", PayItem.status),
    _Index("ix_expenses_settlement", Expense.settlement_id),
    _Index("ix_settlement_requests_settlement", SettlementRequest.settlement_id),
    _Index("ix_attendances_status", Attendance.status),
    _Index("ix_leave_requests_status", LeaveRequest.status),
    _Index("ix_location_pings_trip_at", LocationPing.trip_id, LocationPing.at),
    _Index("ix_driver_shifts_status", DriverShift.status),
    _Index("ix_driver_shifts_vehicle", DriverShift.vehicle_id),
    _Index("ix_payroll_adjustments_driver", _PayrollAdjustment.driver_id),
    _Index("ix_payrolls_driver", _Payroll.driver_id),
    _Index("ix_hr_payslips_employee", _HrPayslip.employee_id),
    _Index("ix_timesheets_employee", _Timesheet.employee_id),
]
