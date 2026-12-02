"""Bộ loại chi phí chuyến mặc định (phí cảng, lo-lo, kiểm hóa, lưu kho bãi...) cho mọi công ty.

Chỉ thêm loại chưa có (theo mã hoặc tên); không sửa loại công ty đã khai báo.
"""

import sqlalchemy as sa
from alembic import op

from tms.services.expense_defaults import DEFAULTS

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    for code, name, inv, group in DEFAULTS:
        conn.execute(sa.text(
            "INSERT INTO expense_categories (code, name, requires_invoice, report_group, active, created_at, updated_at) "
            "SELECT :code, :name, :inv, :grp, true, now(), now() "
            "WHERE NOT EXISTS (SELECT 1 FROM expense_categories WHERE code = :code OR lower(name) = lower(:name))"),
            {"code": code, "name": name, "inv": inv, "grp": group})


def downgrade():
    pass
