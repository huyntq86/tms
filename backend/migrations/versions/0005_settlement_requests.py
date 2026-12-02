"""Giải trừ chi phí: chi phí có / ngoài hóa đơn (quản lý duyệt), phiếu đề nghị giải trừ do tài xế lập."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

MONEY = sa.Numeric(15, 2)


def upgrade():
    op.create_table(
        "settlement_requests",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(20), nullable=False, unique=True),
        sa.Column("driver_id", sa.Integer, sa.ForeignKey("drivers.id"), nullable=False, index=True),
        sa.Column("trip_id", sa.Integer, sa.ForeignKey("trips.id"), index=True),
        sa.Column("container_nos", sa.String(300)),
        sa.Column("requested_total", MONEY, nullable=False),
        sa.Column("status", sa.String(10), nullable=False, index=True),
        sa.Column("note", sa.String(500)),
        sa.Column("review_note", sa.String(255)),
        sa.Column("reviewed_by", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("settlement_id", sa.Integer, sa.ForeignKey("settlements.id")),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    with op.batch_alter_table("expenses") as b:
        b.add_column(sa.Column("has_invoice", sa.Boolean, nullable=False, server_default=sa.true()))
        b.add_column(sa.Column("mgr_status", sa.String(10)))
        b.add_column(sa.Column("mgr_note", sa.String(255)))
        b.add_column(sa.Column("mgr_by", sa.Integer, sa.ForeignKey("users.id")))
        b.add_column(sa.Column("mgr_at", sa.DateTime(timezone=True)))
        b.add_column(sa.Column("request_id", sa.Integer, sa.ForeignKey("settlement_requests.id")))
    op.create_index("ix_expenses_request_id", "expenses", ["request_id"])


def downgrade():
    op.drop_index("ix_expenses_request_id", "expenses")
    with op.batch_alter_table("expenses") as b:
        for c in ("request_id", "mgr_at", "mgr_by", "mgr_note", "mgr_status", "has_invoice"):
            b.drop_column(c)
    op.drop_table("settlement_requests")
