"""Bảng giá: bậc quãng đường (km) và tải trọng (kg), đơn vị / tấn hàng."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("trip_rates") as b:
        b.add_column(sa.Column("km_from", sa.Float))
        b.add_column(sa.Column("km_to", sa.Float))
        b.add_column(sa.Column("weight_from_kg", sa.Integer))
        b.add_column(sa.Column("weight_to_kg", sa.Integer))


def downgrade():
    with op.batch_alter_table("trip_rates") as b:
        for c in ("weight_to_kg", "weight_from_kg", "km_to", "km_from"):
            b.drop_column(c)
