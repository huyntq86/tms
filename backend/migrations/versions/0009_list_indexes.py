"""Chỉ mục (index) cho các danh sách / bộ lọc hay dùng: lọc theo trạng thái, xe bận, chặng theo tài xế, đường đi chuyến."""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

INDEXES = [
    ("ix_trips_status", "trips", "status"),
    ("ix_trips_vehicle", "trips", "vehicle_id"),
    ("ix_trips_trailer", "trips", "trailer_id"),
    ("ix_trips_partner", "trips", "partner_id"),
    ("ix_trip_legs_driver", "trip_legs", "driver_id"),
    ("ix_trip_events_leg", "trip_events", "leg_id"),
    ("ix_containers_status", "containers", "status"),
    ("ix_advances_trip", "advances", "trip_id"),
    ("ix_pay_items_trip", "pay_items", "trip_id"),
    ("ix_pay_items_status", "pay_items", "status"),
    ("ix_expenses_settlement", "expenses", "settlement_id"),
    ("ix_settlement_requests_settlement", "settlement_requests", "settlement_id"),
    ("ix_attendances_status", "attendances", "status"),
    ("ix_leave_requests_status", "leave_requests", "status"),
    ("ix_location_pings_trip_at", "location_pings", "trip_id, at"),
    ("ix_driver_shifts_status", "driver_shifts", "status"),
    ("ix_driver_shifts_vehicle", "driver_shifts", "vehicle_id"),
    ("ix_payroll_adjustments_driver", "payroll_adjustments", "driver_id"),
    ("ix_payrolls_driver", "payrolls", "driver_id"),
    ("ix_hr_payslips_employee", "hr_payslips", "employee_id"),
    ("ix_timesheets_employee", "timesheets", "employee_id"),
]


def upgrade():
    for name, table, cols in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({cols})")


def downgrade():
    for name, _table, _cols in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
