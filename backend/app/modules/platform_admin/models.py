"""Explicit platform administrator allowlist, independent of tenant roles."""

from uuid import UUID, uuid4

from sqlalchemy import Boolean, ForeignKey, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.database.timestamps import TimestampMixin

UUIDType = Uuid(as_uuid=True, native_uuid=False)


class PlatformAdministrator(TimestampMixin, Base):
    """Platform privileges require this explicit record and active flag."""

    __tablename__ = "platform_administrators"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_platform_admin_user"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("users.id", name="fk_platform_admin_user", ondelete="RESTRICT"),
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
