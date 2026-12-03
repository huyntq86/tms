from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Model, TimestampMixin, utcnow


class Role:
    DRIVER = "DRIVER"
    MANAGER = "MANAGER"
    ACCOUNTANT = "ACCOUNTANT"
    CLOSER = "CLOSER"
    ADMIN = "ADMIN"
    DISPATCHER = "DISPATCHER"
    SHIFT_LEAD = "SHIFT_LEAD"
    CASHIER = "CASHIER"
    HR = "HR"
    ALL = (DRIVER, MANAGER, ACCOUNTANT, CLOSER, ADMIN, DISPATCHER, SHIFT_LEAD, CASHIER, HR)
    LABELS = {
        DRIVER: "Tài xế",
        DISPATCHER: "Điều độ viên",
        SHIFT_LEAD: "Trưởng ca điều độ",
        CASHIER: "Thủ quỹ",
        HR: "Nhân sự (HR)",
        MANAGER: "Quản lý đội xe",
        ACCOUNTANT: "Kế toán",
        CLOSER: "Người chốt kỳ",
        ADMIN: "Quản trị",
    }


class UserStatus:
    ACTIVE = "ACTIVE"
    LOCKED = "LOCKED"


class Team(Model):
    """Đội/bộ phận dùng để giới hạn phạm vi dữ liệu của Quản lý."""

    __tablename__ = "teams"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))


class User(TimestampMixin, Model):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(10), default=UserStatus.ACTIVE)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    must_change_password: Mapped[bool] = mapped_column(default=False)

    scopes = relationship("ManagerScope", back_populates="user", cascade="all, delete-orphan")

    @property
    def is_active(self) -> bool:
        return self.status == UserStatus.ACTIVE


class ManagerScope(Model):
    __tablename__ = "manager_scopes"
    __table_args__ = (UniqueConstraint("user_id", "team_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    user = relationship("User", back_populates="scopes")
    team = relationship("Team")


class RolePermission(Model):
    """Phân quyền tùy chỉnh của công ty: thêm (allowed=True) / bỏ (False) một quyền so với mặc định của vai trò."""

    __tablename__ = "role_permissions"
    __table_args__ = (UniqueConstraint("role", "perm"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(20))
    perm: Mapped[str] = mapped_column(String(40))
    allowed: Mapped[bool] = mapped_column(default=True)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AuthSession(Model):
    """Một phiên đăng nhập (họ refresh token). Access token mang sid để có thể thu hồi."""

    __tablename__ = "auth_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    sid: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(50))
    user_agent: Mapped[str | None] = mapped_column(String(255))


class RefreshToken(Model):
    __tablename__ = "refresh_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("auth_sessions.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    session = relationship("AuthSession")
