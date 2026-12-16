"""Cổng báo giá khách hàng: bảng yêu cầu báo giá."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

MONEY = sa.Numeric(15, 2)


def upgrade():
    op.create_table(
        "quote_requests",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(20), nullable=False, unique=True),
        sa.Column("token", sa.String(48), nullable=False, unique=True),
        sa.Column("status", sa.String(12), nullable=False, index=True),
        sa.Column("customer_id", sa.Integer, sa.ForeignKey("customers.id")),
        sa.Column("company_name", sa.String(200)),
        sa.Column("contact_name", sa.String(120), nullable=False),
        sa.Column("phone", sa.String(30), nullable=False),
        sa.Column("email", sa.String(120)),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("containers", sa.JSON, nullable=False),
        sa.Column("weight_kg", sa.Integer),
        sa.Column("pickup_date", sa.Date),
        sa.Column("note", sa.Text),
        sa.Column("origin_text", sa.String(255), nullable=False),
        sa.Column("origin_lat", sa.Float),
        sa.Column("origin_lng", sa.Float),
        sa.Column("origin_location_id", sa.Integer, sa.ForeignKey("locations.id")),
        sa.Column("dest_text", sa.String(255), nullable=False),
        sa.Column("dest_lat", sa.Float),
        sa.Column("dest_lng", sa.Float),
        sa.Column("dest_location_id", sa.Integer, sa.ForeignKey("locations.id")),
        sa.Column("route_km", sa.Float),
        sa.Column("route_minutes", sa.Integer),
        sa.Column("route_source", sa.String(20)),
        sa.Column("route_geometry", sa.JSON),
        sa.Column("km_for_price", sa.Float),
        sa.Column("suggested_price", MONEY),
        sa.Column("suggest_detail", sa.JSON),
        sa.Column("price", MONEY),
        sa.Column("price_note", sa.Text),
        sa.Column("valid_until", sa.Date),
        sa.Column("priced_by", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("priced_at", sa.DateTime(timezone=True)),
        sa.Column("approved_by", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("reason", sa.String(255)),
        sa.Column("customer_reply", sa.String(255)),
        sa.Column("replied_at", sa.DateTime(timezone=True)),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("orders.id")),
        sa.Column("source", sa.String(10), nullable=False, server_default="PORTAL"),
        sa.Column("ip", sa.String(45)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("quote_requests")
