"""Vị trí tài xế thu theo chuyến (không có ca): location_pings.shift_id cho phép NULL."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("location_pings", "shift_id", nullable=True)


def downgrade():
    op.execute("DELETE FROM location_pings WHERE shift_id IS NULL")
    op.alter_column("location_pings", "shift_id", nullable=False)
