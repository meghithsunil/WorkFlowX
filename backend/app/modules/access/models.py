"""Organization-scoped roles and global permissions."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import (
    and_,
    Boolean,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    Table,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from app.database.base import Base
from app.database.timestamps import TimestampMixin

UUIDType = Uuid(as_uuid=True, native_uuid=False)


class ProtectedSystemRoleError(ValueError):
    """Raised when application code tries to mutate a system-managed role."""


def _membership_role_membership_join():
    from app.modules.organizations.models import OrganizationMembership

    return and_(
        OrganizationMembership.id == foreign(MembershipRole.membership_id),
        OrganizationMembership.organization_id
        == foreign(MembershipRole.organization_id),
    )


def _membership_role_role_join():
    return and_(
        Role.id == foreign(MembershipRole.role_id),
        Role.organization_id == MembershipRole.organization_id,
    )

role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column(
        "role_id",
        UUIDType,
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "permission_id",
        UUIDType,
        ForeignKey("permissions.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
)


class Role(TimestampMixin, Base):
    """A role owned by one organization, whether built-in or custom."""

    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_role_org_name"),
        UniqueConstraint("organization_id", "id", name="uq_role_org_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500))
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    organization: Mapped[Organization] = relationship(back_populates="roles")
    permissions: Mapped[list[Permission]] = relationship(
        secondary=role_permissions, back_populates="roles"
    )
    membership_assignments: Mapped[list[MembershipRole]] = relationship(
        back_populates="role",
        cascade="all, delete-orphan",
        primaryjoin=_membership_role_role_join,
    )


class Permission(Base):
    """Global permission catalog; permissions are granted to roles, not users."""

    __tablename__ = "permissions"
    __table_args__ = (
        UniqueConstraint("code", name="uq_permissions_code"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    code: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500))

    roles: Mapped[list[Role]] = relationship(
        secondary=role_permissions, back_populates="permissions"
    )


class MembershipRole(Base):
    """Tenant-aware assignment of an organization role to a membership."""

    __tablename__ = "membership_roles"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_membership_role_membership_same_org",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "role_id"],
            ["roles.organization_id", "roles.id"],
            name="fk_membership_role_role_same_org",
            ondelete="CASCADE",
        ),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        primary_key=True,
    )
    membership_id: Mapped[UUID] = mapped_column(
        UUIDType,
        primary_key=True,
    )
    role_id: Mapped[UUID] = mapped_column(
        UUIDType,
        primary_key=True,
    )

    membership: Mapped[OrganizationMembership] = relationship(
        back_populates="role_assignments",
        primaryjoin=_membership_role_membership_join,
    )
    role: Mapped[Role] = relationship(
        back_populates="membership_assignments",
        primaryjoin=_membership_role_role_join,
    )


@event.listens_for(Session, "before_flush")
def protect_system_roles(session: Session, _flush_context, _instances) -> None:
    """Prevent ordinary ORM writes from changing/removing system roles."""
    for role in session.deleted:
        if isinstance(role, Role) and role.is_system:
            raise ProtectedSystemRoleError("System-managed roles cannot be deleted.")

    for role in session.dirty:
        if not isinstance(role, Role):
            continue
        state = inspect(role)
        was_system = role.is_system or any(
            value is True for value in state.attrs.is_system.history.deleted
        )
        if not was_system:
            continue
        protected_fields = ("organization_id", "name", "description", "is_system", "is_active")
        if any(state.attrs[field].history.has_changes() for field in protected_fields):
            raise ProtectedSystemRoleError(
                "System-managed roles cannot be modified or demoted."
            )
        if state.attrs.permissions.history.has_changes():
            raise ProtectedSystemRoleError(
                "System-managed role permissions cannot be changed."
            )
