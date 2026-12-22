"""SQLAlchemy models for organization request and workflow management."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    and_,
    event,
    inspect,
)
from sqlalchemy.orm import Mapped, Session, foreign, mapped_column, relationship

from app.database.base import Base
from app.database.timestamps import TimestampMixin
from app.database.types import UTCDateTime, utc_now
from app.modules.organizations.models import (
    Department,
    Organization,
    OrganizationMembership,
)

UUIDType = Uuid(as_uuid=True, native_uuid=False)
TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


class RequestType(TimestampMixin, Base):
    """Tenant-owned category for reusable request templates."""

    __tablename__ = "request_types"
    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_request_type_org_code"),
        UniqueConstraint("organization_id", "id", name="uq_request_type_org_id"),
        Index("ix_request_type_org_active", "organization_id", "is_active"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_request_type_org", ondelete="RESTRICT"),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1000))
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)
    approval_required: Mapped[bool] = mapped_column(
        default=False, server_default="0", nullable=False
    )

    organization: Mapped[Organization] = relationship()
    templates: Mapped[list[RequestTemplate]] = relationship(
        back_populates="request_type",
        primaryjoin=lambda: and_(
            RequestType.organization_id == RequestTemplate.organization_id,
            RequestType.id == foreign(RequestTemplate.request_type_id),
        ),
        cascade="save-update, merge",
    )


class RequestTemplate(TimestampMixin, Base):
    """Reusable template identity; published definitions live in versions."""

    __tablename__ = "request_templates"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "request_type_id", "slug", name="uq_request_template_type_slug"
        ),
        UniqueConstraint("organization_id", "id", name="uq_request_template_org_id"),
        ForeignKeyConstraint(
            ["organization_id", "request_type_id"],
            ["request_types.organization_id", "request_types.id"],
            name="fk_request_template_type_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_request_template_org_active", "organization_id", "is_active"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_request_template_org", ondelete="RESTRICT"),
        nullable=False,
    )
    request_type_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(String(2000))
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)

    request_type: Mapped[RequestType] = relationship(
        back_populates="templates",
        primaryjoin=lambda: and_(
            RequestTemplate.organization_id == RequestType.organization_id,
            foreign(RequestTemplate.request_type_id) == RequestType.id,
        ),
        foreign_keys=lambda: [RequestTemplate.request_type_id],
    )
    versions: Mapped[list[RequestTemplateVersion]] = relationship(
        back_populates="template",
        primaryjoin=lambda: and_(
            RequestTemplate.organization_id == RequestTemplateVersion.organization_id,
            RequestTemplate.id == foreign(RequestTemplateVersion.template_id),
        ),
        cascade="save-update, merge",
        order_by="RequestTemplateVersion.version_number",
    )


class RequestTemplateVersion(TimestampMixin, Base):
    """Versioned form definition; published rows are immutable."""

    __tablename__ = "request_template_versions"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "template_id",
            "version_number",
            name="uq_request_template_version_number",
        ),
        UniqueConstraint(
            "organization_id", "template_id", "id", name="uq_request_template_version_scope"
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED')", name="ck_request_template_version_status"
        ),
        CheckConstraint(
            "(status = 'DRAFT' AND published_at IS NULL) OR "
            "(status = 'PUBLISHED' AND published_at IS NOT NULL)",
            name="ck_request_template_version_publication_state",
        ),
        ForeignKeyConstraint(
            ["organization_id", "template_id"],
            ["request_templates.organization_id", "request_templates.id"],
            name="fk_request_template_version_template_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "created_by_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_request_template_version_creator_same_org",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_request_template_version_org_template_status",
            "organization_id",
            "template_id",
            "status",
            "version_number",
        ),
        Index(
            "ix_request_template_version_org_creator",
            "organization_id",
            "created_by_membership_id",
        ),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_request_template_version_org", ondelete="RESTRICT"),
        nullable=False,
    )
    template_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    version_number: Mapped[int] = mapped_column(nullable=False)
    definition_version: Mapped[int] = mapped_column(default=1, nullable=False)
    form_definition: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    ui_schema: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="DRAFT", nullable=False)
    created_by_membership_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    template: Mapped[RequestTemplate] = relationship(
        back_populates="versions",
        primaryjoin=lambda: and_(
            RequestTemplateVersion.organization_id == RequestTemplate.organization_id,
            foreign(RequestTemplateVersion.template_id) == RequestTemplate.id,
        ),
        foreign_keys=lambda: [RequestTemplateVersion.template_id],
    )
    creator: Mapped[OrganizationMembership] = relationship(
        primaryjoin=lambda: and_(
            RequestTemplateVersion.organization_id == OrganizationMembership.organization_id,
            foreign(RequestTemplateVersion.created_by_membership_id)
            == OrganizationMembership.id,
        ),
        foreign_keys=lambda: [RequestTemplateVersion.created_by_membership_id],
    )


class BusinessRequest(TimestampMixin, Base):
    """Tenant-scoped request; no approval/workflow execution state is modeled."""

    __tablename__ = "business_requests"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "submission_key_hash", name="uq_business_request_submission_key"
        ),
        UniqueConstraint("organization_id", "id", name="uq_business_request_org_id"),
        UniqueConstraint(
            "organization_id", "id", "requester_membership_id",
            name="uq_business_request_requester_scope",
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'SUBMITTED', 'WITHDRAWN', 'CANCELLED', 'APPROVED', 'REJECTED')",
            name="ck_business_request_status",
        ),
        ForeignKeyConstraint(
            ["organization_id", "requester_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_business_request_requester_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "department_id"],
            ["departments.organization_id", "departments.id"],
            name="fk_business_request_department_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "template_id", "template_version_id"],
            [
                "request_template_versions.organization_id",
                "request_template_versions.template_id",
                "request_template_versions.id",
            ],
            name="fk_business_request_template_version_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_business_request_org_status_created", "organization_id", "status", "created_at", "id"),
        Index("ix_business_request_org_requester_created", "organization_id", "requester_membership_id", "created_at", "id"),
        Index("ix_business_request_org_department_status", "organization_id", "department_id", "status", "created_at"),
        Index("ix_business_request_org_template_version", "organization_id", "template_id", "template_version_id"),
        Index("ix_business_request_org_template_created", "organization_id", "template_id", "created_at"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_business_request_org", ondelete="RESTRICT"),
        nullable=False,
    )
    requester_membership_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    department_id: Mapped[UUID | None] = mapped_column(UUIDType)
    template_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    template_version_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    form_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="DRAFT", nullable=False)
    submission_key_hash: Mapped[str | None] = mapped_column(String(64))
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    requester: Mapped[OrganizationMembership] = relationship(
        primaryjoin=lambda: and_(
            BusinessRequest.organization_id == OrganizationMembership.organization_id,
            foreign(BusinessRequest.requester_membership_id) == OrganizationMembership.id,
        ),
        foreign_keys=lambda: [BusinessRequest.requester_membership_id],
    )
    department: Mapped[Department | None] = relationship(
        primaryjoin=lambda: and_(
            BusinessRequest.organization_id == Department.organization_id,
            foreign(BusinessRequest.department_id) == Department.id,
        ),
        foreign_keys=lambda: [BusinessRequest.department_id],
    )
    template_version: Mapped[RequestTemplateVersion] = relationship(
        primaryjoin=lambda: and_(
            BusinessRequest.organization_id == RequestTemplateVersion.organization_id,
            BusinessRequest.template_id == RequestTemplateVersion.template_id,
            foreign(BusinessRequest.template_version_id) == RequestTemplateVersion.id,
        ),
        foreign_keys=lambda: [BusinessRequest.template_version_id],
    )
    status_history: Mapped[list[RequestStatusHistory]] = relationship(
        back_populates="request",
        primaryjoin=lambda: and_(
            BusinessRequest.organization_id == RequestStatusHistory.organization_id,
            BusinessRequest.id == foreign(RequestStatusHistory.request_id),
        ),
        cascade="save-update, merge",
        order_by="RequestStatusHistory.sequence_number",
    )
    comments: Mapped[list[RequestComment]] = relationship(
        back_populates="request",
        primaryjoin=lambda: and_(
            BusinessRequest.organization_id == RequestComment.organization_id,
            BusinessRequest.id == foreign(RequestComment.request_id),
        ),
        cascade="save-update, merge",
    )
    attachments: Mapped[list[RequestAttachment]] = relationship(
        back_populates="request",
        primaryjoin=lambda: and_(
            BusinessRequest.organization_id == RequestAttachment.organization_id,
            BusinessRequest.id == foreign(RequestAttachment.request_id),
        ),
        cascade="save-update, merge",
    )


class RequestStatusHistory(Base):
    """Append-only status transition history for a business request."""

    __tablename__ = "request_status_history"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "request_id", "sequence_number", name="uq_request_history_sequence"
        ),
        CheckConstraint(
            "to_status IN ('DRAFT', 'SUBMITTED', 'WITHDRAWN', 'CANCELLED', 'APPROVED', 'REJECTED')",
            name="ck_request_history_to_status",
        ),
        CheckConstraint(
            "from_status IS NULL OR from_status IN ('DRAFT', 'SUBMITTED', 'WITHDRAWN', 'CANCELLED', 'APPROVED', 'REJECTED')",
            name="ck_request_history_from_status",
        ),
        ForeignKeyConstraint(
            ["organization_id", "request_id"],
            ["business_requests.organization_id", "business_requests.id"],
            name="fk_request_history_request_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "actor_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_request_history_actor_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_request_history_request_time", "organization_id", "request_id", "created_at"),
        Index("ix_request_history_org_actor", "organization_id", "actor_membership_id"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_request_history_org", ondelete="RESTRICT"),
        nullable=False,
    )
    request_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    sequence_number: Mapped[int] = mapped_column(nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_membership_id: Mapped[UUID | None] = mapped_column(UUIDType)
    reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)

    request: Mapped[BusinessRequest] = relationship(
        back_populates="status_history",
        primaryjoin=lambda: and_(
            RequestStatusHistory.organization_id == BusinessRequest.organization_id,
            foreign(RequestStatusHistory.request_id) == BusinessRequest.id,
        ),
        foreign_keys=lambda: [RequestStatusHistory.request_id],
    )
    actor: Mapped[OrganizationMembership | None] = relationship(
        primaryjoin=lambda: and_(
            RequestStatusHistory.organization_id == OrganizationMembership.organization_id,
            foreign(RequestStatusHistory.actor_membership_id) == OrganizationMembership.id,
        ),
        foreign_keys=lambda: [RequestStatusHistory.actor_membership_id],
    )


class RequestComment(Base):
    """Request comment; content is not copied into audit metadata."""

    __tablename__ = "request_comments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "request_id"],
            ["business_requests.organization_id", "business_requests.id"],
            name="fk_request_comment_request_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "author_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_request_comment_author_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_request_comment_org_request_time", "organization_id", "request_id", "created_at", "id"),
        Index("ix_request_comment_org_author", "organization_id", "author_membership_id"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_request_comment_org", ondelete="RESTRICT"),
        nullable=False,
    )
    request_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    author_membership_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    request: Mapped[BusinessRequest] = relationship(
        back_populates="comments",
        primaryjoin=lambda: and_(
            RequestComment.organization_id == BusinessRequest.organization_id,
            foreign(RequestComment.request_id) == BusinessRequest.id,
        ),
        foreign_keys=lambda: [RequestComment.request_id],
    )
    author: Mapped[OrganizationMembership] = relationship(
        primaryjoin=lambda: and_(
            RequestComment.organization_id == OrganizationMembership.organization_id,
            foreign(RequestComment.author_membership_id) == OrganizationMembership.id,
        ),
        foreign_keys=lambda: [RequestComment.author_membership_id],
    )


class RequestAttachment(Base):
    """Private attachment metadata; no public-storage path is represented."""

    __tablename__ = "request_attachments"
    __table_args__ = (
        UniqueConstraint("storage_key", name="uq_request_attachment_storage_key"),
        CheckConstraint("size_bytes > 0", name="ck_request_attachment_positive_size"),
        CheckConstraint(
            "scan_status IN ('QUARANTINED', 'CLEAN', 'REJECTED', 'SCAN_FAILED')",
            name="ck_request_attachment_scan_status",
        ),
        ForeignKeyConstraint(
            ["organization_id", "request_id"],
            ["business_requests.organization_id", "business_requests.id"],
            name="fk_request_attachment_request_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "uploaded_by_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_request_attachment_uploader_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_request_attachment_org_request_time", "organization_id", "request_id", "created_at"),
        Index("ix_request_attachment_org_uploader", "organization_id", "uploaded_by_membership_id"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_request_attachment_org", ondelete="RESTRICT"),
        nullable=False,
    )
    request_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    uploaded_by_membership_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(128), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    media_type: Mapped[str] = mapped_column(String(150), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256_hex: Mapped[str] = mapped_column(String(64), nullable=False)
    scan_status: Mapped[str] = mapped_column(String(16), default="QUARANTINED", nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    request: Mapped[BusinessRequest] = relationship(
        back_populates="attachments",
        primaryjoin=lambda: and_(
            RequestAttachment.organization_id == BusinessRequest.organization_id,
            foreign(RequestAttachment.request_id) == BusinessRequest.id,
        ),
        foreign_keys=lambda: [RequestAttachment.request_id],
    )
    uploader: Mapped[OrganizationMembership] = relationship(
        primaryjoin=lambda: and_(
            RequestAttachment.organization_id == OrganizationMembership.organization_id,
            foreign(RequestAttachment.uploaded_by_membership_id) == OrganizationMembership.id,
        ),
        foreign_keys=lambda: [RequestAttachment.uploaded_by_membership_id],
    )


class ImmutablePublishedTemplateVersionError(ValueError):
    """Raised when an already-published template version is mutated."""


@event.listens_for(Session, "before_flush")
def prevent_published_template_version_mutation(session: Session, _ctx, _instances) -> None:
    """Protect published versions from ORM updates and deletes."""
    for version in session.deleted:
        if not isinstance(version, RequestTemplateVersion):
            continue
        if _persisted_template_version_status(session, version) == "PUBLISHED":
            raise ImmutablePublishedTemplateVersionError(
                "Published request-template versions are immutable."
            )
    for version in session.dirty:
        if not isinstance(version, RequestTemplateVersion):
            continue
        if _persisted_template_version_status(session, version) == "PUBLISHED":
            raise ImmutablePublishedTemplateVersionError(
                "Published request-template versions are immutable."
            )


def _persisted_template_version_status(
    session: Session, version: RequestTemplateVersion
) -> str | None:
    """Read persisted state without invoking autoflush inside before_flush."""
    if not inspect(version).persistent:
        return None
    table = RequestTemplateVersion.__table__
    statement = table.select().with_only_columns(table.c.status).where(table.c.id == version.id)
    return session.connection().execute(statement).scalar_one_or_none()
