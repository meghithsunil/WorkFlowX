"""Organization, membership, and department SQLAlchemy models."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    and_,
    Boolean,
    CheckConstraint,
    Computed,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, Session, foreign, mapped_column, relationship
from sqlalchemy import event, inspect

from app.database.base import Base
from app.database.timestamps import TimestampMixin
from app.database.types import UTCDateTime, utc_now

UUIDType = Uuid(as_uuid=True, native_uuid=False)


def _membership_role_membership_join():
    from app.modules.access.models import MembershipRole

    return and_(
        OrganizationMembership.id == foreign(MembershipRole.membership_id),
        OrganizationMembership.organization_id
        == foreign(MembershipRole.organization_id),
    )


def _department_membership_membership_join():
    return and_(
        OrganizationMembership.id == foreign(DepartmentMembership.membership_id),
        OrganizationMembership.organization_id
        == foreign(DepartmentMembership.organization_id),
    )


def _department_membership_department_join():
    return and_(
        Department.id == foreign(DepartmentMembership.department_id),
        Department.organization_id == DepartmentMembership.organization_id,
    )


class Organization(TimestampMixin, Base):
    __tablename__ = "organizations"
    __table_args__ = (
        UniqueConstraint("slug", name="uq_organizations_slug"),
        UniqueConstraint("company_email", name="uq_organizations_company_email"),
        CheckConstraint(
            "(status = 'active' AND is_active = 1) OR "
            "(status IN ('pending_verification', 'suspended') AND is_active = 0)",
            name="ck_organizations_status_active_consistency",
        ),
        CheckConstraint(
            "registration_mode IS NULL OR "
            "registration_mode IN ('self_service', 'enterprise')",
            name="ck_organizations_registration_mode",
        ),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    company_email: Mapped[str | None] = mapped_column(String(320))
    company_phone: Mapped[str | None] = mapped_column(String(40))
    website: Mapped[str | None] = mapped_column(String(255))
    registration_mode: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending_verification"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    memberships: Mapped[list[OrganizationMembership]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )
    roles: Mapped[list[Role]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )
    departments: Mapped[list[Department]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )
    applications: Mapped[list[OrganizationApplication]] = relationship(
        back_populates="organization"
    )


class OrganizationApplication(TimestampMixin, Base):
    """Platform-reviewed enterprise application with immutable review history."""

    __tablename__ = "organization_applications"
    __table_args__ = (
        UniqueConstraint(
            "pending_company_email", name="uq_org_app_pending_company_email"
        ),
        UniqueConstraint("organization_id", name="uq_org_app_organization"),
        CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED')",
            name="ck_org_app_status",
        ),
        CheckConstraint(
            "(status = 'PENDING' AND reviewed_at IS NULL "
            "AND reviewed_by_platform_admin_id IS NULL AND organization_id IS NULL "
            "AND rejection_reason IS NULL) OR "
            "(status = 'APPROVED' AND reviewed_at IS NOT NULL "
            "AND reviewed_by_platform_admin_id IS NOT NULL AND organization_id IS NOT NULL "
            "AND rejection_reason IS NULL) OR "
            "(status = 'REJECTED' AND reviewed_at IS NOT NULL "
            "AND reviewed_by_platform_admin_id IS NOT NULL AND organization_id IS NULL "
            "AND rejection_reason IS NOT NULL)",
            name="ck_org_app_review_state",
        ),
        Index("ix_org_app_status_submitted", "status", "submitted_at"),
        Index("ix_org_app_applicant", "applicant_user_id", "submitted_at"),
        Index("ix_org_app_reviewer", "reviewed_by_platform_admin_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    company_name: Mapped[str] = mapped_column(String(200), nullable=False)
    company_email: Mapped[str] = mapped_column(String(320), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    pending_company_email: Mapped[str | None] = mapped_column(
        String(320),
        Computed("CASE WHEN status = 'PENDING' THEN company_email ELSE NULL END"),
    )
    company_phone: Mapped[str | None] = mapped_column(String(40))
    website: Mapped[str | None] = mapped_column(String(255))
    applicant_user_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("users.id", name="fk_org_app_applicant_user", ondelete="RESTRICT"),
        nullable=False,
    )
    applicant_name: Mapped[str] = mapped_column(String(200), nullable=False)
    applicant_email: Mapped[str] = mapped_column(String(320), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    submitted_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    reviewed_by_platform_admin_id: Mapped[UUID | None] = mapped_column(
        UUIDType,
        ForeignKey(
            "platform_administrators.id",
            name="fk_org_app_reviewer",
            ondelete="RESTRICT",
        ),
    )
    rejection_reason: Mapped[str | None] = mapped_column(String(1000))
    organization_id: Mapped[UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_org_app_organization", ondelete="RESTRICT"),
    )

    applicant: Mapped[User] = relationship()
    organization: Mapped[Organization | None] = relationship(
        back_populates="applications"
    )


class OrganizationMembership(TimestampMixin, Base):
    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "user_id", name="uq_membership_org_user"
        ),
        # Composite unique key is referenced by tenant-aware association FKs.
        UniqueConstraint("organization_id", "id", name="uq_membership_org_id"),
        Index("ix_membership_org_status", "organization_id", "status"),
        CheckConstraint("status IN ('active', 'inactive', 'removed')", name="ck_membership_status"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    title: Mapped[str | None] = mapped_column(String(150))
    deactivated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    organization: Mapped[Organization] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship(back_populates="memberships")
    role_assignments: Mapped[list[MembershipRole]] = relationship(
        back_populates="membership",
        cascade="all, delete-orphan",
        primaryjoin=_membership_role_membership_join,
    )
    department_assignments: Mapped[list[DepartmentMembership]] = relationship(
        back_populates="membership",
        cascade="all, delete-orphan",
        primaryjoin=_department_membership_membership_join,
    )


class Department(TimestampMixin, Base):
    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_department_org_name"),
        UniqueConstraint("organization_id", "id", name="uq_department_org_id"),
        CheckConstraint("parent_department_id IS NULL OR parent_department_id <> id", name="ck_department_not_self_parent"),
        ForeignKeyConstraint(
            ["organization_id", "parent_department_id"],
            ["departments.organization_id", "departments.id"],
            name="fk_department_parent_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_department_org", "organization_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    parent_department_id: Mapped[UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("departments.id", ondelete="RESTRICT"),
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    organization: Mapped[Organization] = relationship(back_populates="departments")
    parent: Mapped[Department | None] = relationship(
        remote_side="Department.id",
        foreign_keys=[parent_department_id],
        back_populates="children",
    )
    children: Mapped[list[Department]] = relationship(
        foreign_keys=[parent_department_id], back_populates="parent"
    )
    membership_assignments: Mapped[list[DepartmentMembership]] = relationship(
        back_populates="department",
        cascade="all, delete-orphan",
        primaryjoin=_department_membership_department_join,
    )


class DepartmentMembership(Base):
    """Tenant-aware association between an organization membership and department."""

    __tablename__ = "department_memberships"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_dept_membership_membership_same_org",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "department_id"],
            ["departments.organization_id", "departments.id"],
            name="fk_dept_membership_department_same_org",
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
    department_id: Mapped[UUID] = mapped_column(
        UUIDType,
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    membership: Mapped[OrganizationMembership] = relationship(
        back_populates="department_assignments",
        primaryjoin=_department_membership_membership_join,
    )
    department: Mapped[Department] = relationship(
        back_populates="membership_assignments",
        primaryjoin=_department_membership_department_join,
    )


class OrganizationInvitation(TimestampMixin, Base):
    """Single-use invitation; only a token digest is persisted."""
    __tablename__ = "organization_invitations"
    __table_args__ = (
        UniqueConstraint("organization_id", "pending_email", name="uq_org_invitation_pending_email"),
        UniqueConstraint("token_hash", name="uq_org_invitation_token_hash"),
        CheckConstraint("status IN ('pending', 'accepted', 'revoked', 'expired')", name="ck_org_invitation_status"),
        ForeignKeyConstraint(["organization_id", "invited_by_membership_id"], ["organization_memberships.organization_id", "organization_memberships.id"], name="fk_org_invitation_inviter", ondelete="RESTRICT"),
        ForeignKeyConstraint(["organization_id", "membership_id"], ["organization_memberships.organization_id", "organization_memberships.id"], name="fk_org_invitation_membership", ondelete="RESTRICT"),
        Index("ix_org_invitation_org_status", "organization_id", "status"),
        Index("ix_org_invitation_email_status", "organization_id", "email", "status"),
        Index("ix_org_invitation_inviter", "organization_id", "invited_by_membership_id"),
        Index("ix_org_invitation_membership", "organization_id", "membership_id"),
        Index("ix_org_invitation_accepted_user", "accepted_by_user_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )
    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    pending_email: Mapped[str | None] = mapped_column(
        String(320), Computed("CASE WHEN status = 'pending' THEN email ELSE NULL END")
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    invited_by_membership_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    accepted_by_user_id: Mapped[UUID | None] = mapped_column(UUIDType, ForeignKey("users.id", ondelete="RESTRICT"))
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    membership_id: Mapped[UUID | None] = mapped_column(UUIDType)
    role_ids_json: Mapped[str] = mapped_column(String(4000), nullable=False, default="[]")
    department_ids_json: Mapped[str] = mapped_column(String(4000), nullable=False, default="[]")


class AuditEvent(Base):
    """Append-only, minimized audit record for organization administration."""
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_org_created", "organization_id", "created_at"),
        Index("ix_audit_actor_created", "actor_user_id", "created_at"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )
    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID | None] = mapped_column(UUIDType, ForeignKey("organizations.id", ondelete="RESTRICT"))
    actor_user_id: Mapped[UUID | None] = mapped_column(UUIDType, ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(36))
    metadata_json: Mapped[str] = mapped_column(String(4000), nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)


class ImmutableAuditEventError(ValueError):
    """Raised when an append-only audit event is changed or removed."""


@event.listens_for(Session, "before_flush")
def prevent_audit_event_mutation(session: Session, _flush_context, _instances) -> None:
    if any(isinstance(item, AuditEvent) for item in session.deleted):
        raise ImmutableAuditEventError("Audit events are append-only.")
    for item in session.dirty:
        if isinstance(item, AuditEvent) and inspect(item).modified:
            raise ImmutableAuditEventError("Audit events are append-only.")
