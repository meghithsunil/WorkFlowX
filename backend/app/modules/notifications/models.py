"""Tenant-scoped in-app notification persistence model."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Uuid,
    and_,
)
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship

from app.database.base import Base
from app.database.types import UTCDateTime, utc_now
from app.modules.organizations.models import Organization, OrganizationMembership

UUIDType = Uuid(as_uuid=True, native_uuid=False)
TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

NOTIFICATION_EVENT_TYPES = (
    "APPROVAL_TASK_ASSIGNED",
    "REQUEST_APPROVED",
    "REQUEST_REJECTED",
    "REQUEST_WITHDRAWN",
    "REQUEST_CANCELLED",
)


class Notification(Base):
    """In-app notification owned by one organization membership."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ("
            "'APPROVAL_TASK_ASSIGNED', "
            "'REQUEST_APPROVED', "
            "'REQUEST_REJECTED', "
            "'REQUEST_WITHDRAWN', "
            "'REQUEST_CANCELLED'"
            ")",
            name="ck_notification_event_type",
        ),
        ForeignKeyConstraint(
            ["organization_id", "recipient_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_notification_recipient_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "request_id"],
            ["business_requests.organization_id", "business_requests.id"],
            name="fk_notification_request_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "task_id"],
            ["approval_tasks.organization_id", "approval_tasks.id"],
            name="fk_notification_task_same_org",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_notification_org_recipient_read_created",
            "organization_id",
            "recipient_membership_id",
            "read_at",
            "created_at",
        ),
        Index(
            "ix_notification_org_recipient_created",
            "organization_id",
            "recipient_membership_id",
            "created_at",
        ),
        Index("ix_notification_org_request", "organization_id", "request_id"),
        Index("ix_notification_org_task", "organization_id", "task_id"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_notification_org", ondelete="RESTRICT"),
        nullable=False,
    )
    recipient_membership_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    request_id: Mapped[UUID | None] = mapped_column(UUIDType, nullable=True)
    task_id: Mapped[UUID | None] = mapped_column(UUIDType, nullable=True)
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    message: Mapped[str] = mapped_column(String(500), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    organization: Mapped[Organization] = relationship()
    recipient_membership: Mapped[OrganizationMembership] = relationship(
        primaryjoin=lambda: and_(
            Notification.organization_id == OrganizationMembership.organization_id,
            foreign(Notification.recipient_membership_id) == OrganizationMembership.id,
        ),
        foreign_keys=lambda: [Notification.recipient_membership_id],
    )
