"""Lệnh hãng tàu / cảng theo từng chặng: số lệnh, mã PIN, hạn lệnh, ghi chú."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("trip_legs", sa.Column("order_no", sa.String(60), nullable=True))
    op.add_column("trip_legs", sa.Column("order_pin", sa.String(60), nullable=True))
    op.add_column("trip_legs", sa.Column("order_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("trip_legs", sa.Column("order_note", sa.String(255), nullable=True))


def downgrade():
    for c in ("order_note", "order_expires_at", "order_pin", "order_no"):
        op.drop_column("trip_legs", c)
