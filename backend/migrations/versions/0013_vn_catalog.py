"""Danh mục mẫu: hãng tàu container và cảng / depot / ICD đang hoạt động tại Việt Nam (chỉ thêm cái chưa có)."""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    from tms.services.vn_catalog import seed

    seed(op.get_bind())


def downgrade():
    pass  # dữ liệu danh mục: giữ lại (có thể đã được dùng trong đơn hàng / chuyến)
