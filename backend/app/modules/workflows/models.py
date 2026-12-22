"""Tenant-scoped persistence foundation for sequential approvals.

No workflow execution or API behavior lives in this module. Published workflow
versions and their steps are immutable; approval decisions and workflow events
are append-only through the ORM.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    and_,
    event,
    inspect as sa_inspect,
    select,
)
from sqlalchemy.orm import Mapped, Session, foreign, mapped_column, relationship

from app.database.base import Base
from app.database.timestamps import TimestampMixin
from app.database.types import UTCDateTime, utc_now
from app.modules.access.models import Permission
from app.modules.organizations.models import (
    Department,
    Organization,
    OrganizationMembership,
)
from app.modules.requests.models import BusinessRequest, RequestType

UUIDType = Uuid(as_uuid=True, native_uuid=False)
TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

APPROVER_PERMISSION_CODES = (
    "approvals.approve.department",
    "approvals.approve.finance",
)
APPROVER_SCOPES = ("ORGANIZATION", "REQUEST_DEPARTMENT")
REJECTION_BEHAVIORS = ("REJECT_REQUEST", "RETURN_TO_REQUESTER")


class WorkflowDefinition(TimestampMixin, Base):
    """One organization-owned workflow configuration for a request type."""

    __tablename__ = "workflow_definitions"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_workflow_definition_org_id"),
        UniqueConstraint("organization_id", "code", name="uq_workflow_definition_org_code"),
        UniqueConstraint(
            "organization_id", "request_type_id", name="uq_workflow_definition_request_type"
        ),
        ForeignKeyConstraint(
            ["organization_id", "request_type_id"],
            ["request_types.organization_id", "request_types.id"],
            name="fk_workflow_definition_request_type_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_workflow_definition_org_active", "organization_id", "is_active"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_workflow_definition_org", ondelete="RESTRICT"),
        nullable=False,
    )
    request_type_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    code: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)

    organization: Mapped[Organization] = relationship()
    request_type: Mapped[RequestType] = relationship(
        primaryjoin=lambda: and_(
            WorkflowDefinition.organization_id == RequestType.organization_id,
            foreign(WorkflowDefinition.request_type_id) == RequestType.id,
        ),
        foreign_keys=lambda: [WorkflowDefinition.request_type_id],
    )
    versions: Mapped[list[WorkflowVersion]] = relationship(
        back_populates="definition",
        primaryjoin=lambda: and_(
            WorkflowDefinition.organization_id == WorkflowVersion.organization_id,
            WorkflowDefinition.id == foreign(WorkflowVersion.workflow_definition_id),
        ),
        cascade="save-update, merge",
        order_by="WorkflowVersion.version_number",
    )


class WorkflowVersion(TimestampMixin, Base):
    """Versioned workflow; published rows cannot be edited or removed."""

    __tablename__ = "workflow_versions"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "workflow_definition_id", "version_number",
            name="uq_workflow_version_number",
        ),
        UniqueConstraint(
            "organization_id", "workflow_definition_id", "id",
            name="uq_workflow_version_scope",
        ),
        UniqueConstraint("organization_id", "id", name="uq_workflow_version_org_id"),
        CheckConstraint("status IN ('DRAFT', 'PUBLISHED')", name="ck_workflow_version_status"),
        CheckConstraint(
            "(status = 'DRAFT' AND published_at IS NULL) OR "
            "(status = 'PUBLISHED' AND published_at IS NOT NULL)",
            name="ck_workflow_version_publication_state",
        ),
        CheckConstraint("version_number > 0", name="ck_workflow_version_positive_number"),
        ForeignKeyConstraint(
            ["organization_id", "workflow_definition_id"],
            ["workflow_definitions.organization_id", "workflow_definitions.id"],
            name="fk_workflow_version_definition_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "created_by_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_workflow_version_creator_same_org",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_workflow_version_org_definition_status",
            "organization_id", "workflow_definition_id", "status", "version_number",
        ),
        Index("ix_workflow_version_org_creator", "organization_id", "created_by_membership_id"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_workflow_version_org", ondelete="RESTRICT"),
        nullable=False,
    )
    workflow_definition_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    version_number: Mapped[int] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="DRAFT", nullable=False)
    created_by_membership_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    definition: Mapped[WorkflowDefinition] = relationship(
        back_populates="versions",
        primaryjoin=lambda: and_(
            WorkflowVersion.organization_id == WorkflowDefinition.organization_id,
            foreign(WorkflowVersion.workflow_definition_id) == WorkflowDefinition.id,
        ),
        foreign_keys=lambda: [WorkflowVersion.workflow_definition_id],
    )
    creator: Mapped[OrganizationMembership] = relationship(
        primaryjoin=lambda: and_(
            WorkflowVersion.organization_id == OrganizationMembership.organization_id,
            foreign(WorkflowVersion.created_by_membership_id) == OrganizationMembership.id,
        ),
        foreign_keys=lambda: [WorkflowVersion.created_by_membership_id],
    )
    steps: Mapped[list[WorkflowStep]] = relationship(
        back_populates="workflow_version",
        primaryjoin=lambda: and_(
            WorkflowVersion.organization_id == WorkflowStep.organization_id,
            WorkflowVersion.id == foreign(WorkflowStep.workflow_version_id),
        ),
        cascade="save-update, merge",
        order_by="WorkflowStep.sequence_number",
    )


class WorkflowStep(Base):
    """Validated, ordered approver rule within one workflow version."""

    __tablename__ = "workflow_steps"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "workflow_version_id", "sequence_number",
            name="uq_workflow_step_sequence",
        ),
        UniqueConstraint(
            "organization_id", "workflow_version_id", "id",
            name="uq_workflow_step_scope",
        ),
        CheckConstraint("sequence_number > 0", name="ck_workflow_step_positive_sequence"),
        CheckConstraint(
            "approver_permission_code IN "
            "('approvals.approve.department', 'approvals.approve.finance')",
            name="ck_workflow_step_approver_permission",
        ),
        CheckConstraint(
            "approver_scope IN ('ORGANIZATION', 'REQUEST_DEPARTMENT')",
            name="ck_workflow_step_approver_scope",
        ),
        CheckConstraint(
            "(approver_permission_code = 'approvals.approve.department' "
            "AND approver_scope = 'REQUEST_DEPARTMENT') OR "
            "(approver_permission_code = 'approvals.approve.finance' "
            "AND approver_scope = 'ORGANIZATION')",
            name="ck_workflow_step_permission_scope_pair",
        ),
        CheckConstraint(
            "approver_scope = 'REQUEST_DEPARTMENT' OR department_id IS NULL",
            name="ck_workflow_step_department_scope",
        ),
        CheckConstraint(
            "rejection_behavior IN ('REJECT_REQUEST', 'RETURN_TO_REQUESTER')",
            name="ck_workflow_step_rejection_behavior",
        ),
        ForeignKeyConstraint(
            ["organization_id", "workflow_version_id"],
            ["workflow_versions.organization_id", "workflow_versions.id"],
            name="fk_workflow_step_version_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "department_id"],
            ["departments.organization_id", "departments.id"],
            name="fk_workflow_step_department_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_workflow_step_org_permission", "organization_id", "approver_permission_code"),
        Index("ix_workflow_step_permission", "approver_permission_code"),
        Index("ix_workflow_step_org_department", "organization_id", "department_id"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_workflow_step_org", ondelete="RESTRICT"),
        nullable=False,
    )
    workflow_version_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    sequence_number: Mapped[int] = mapped_column(nullable=False)
    label: Mapped[str] = mapped_column(String(150), nullable=False)
    approver_permission_code: Mapped[str] = mapped_column(
        String(120), ForeignKey("permissions.code", name="fk_workflow_step_permission"), nullable=False
    )
    approver_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    department_id: Mapped[UUID | None] = mapped_column(UUIDType)
    rejection_behavior: Mapped[str] = mapped_column(
        String(32), default="REJECT_REQUEST", nullable=False
    )

    workflow_version: Mapped[WorkflowVersion] = relationship(
        back_populates="steps",
        primaryjoin=lambda: and_(
            WorkflowStep.organization_id == WorkflowVersion.organization_id,
            foreign(WorkflowStep.workflow_version_id) == WorkflowVersion.id,
        ),
        foreign_keys=lambda: [WorkflowStep.workflow_version_id],
    )
    permission: Mapped[Permission] = relationship()
    department: Mapped[Department | None] = relationship(
        primaryjoin=lambda: and_(
            WorkflowStep.organization_id == Department.organization_id,
            foreign(WorkflowStep.department_id) == Department.id,
        ),
        foreign_keys=lambda: [WorkflowStep.department_id],
    )


class WorkflowRun(Base):
    """Single sequential execution for a request and published version."""

    __tablename__ = "workflow_runs"
    __table_args__ = (
        UniqueConstraint("organization_id", "request_id", name="uq_workflow_run_request"),
        UniqueConstraint("organization_id", "id", name="uq_workflow_run_org_id"),
        UniqueConstraint(
            "organization_id", "id", "workflow_version_id", "requester_membership_id",
            name="uq_workflow_run_task_scope",
        ),
        CheckConstraint(
            "state IN ('ACTIVE', 'APPROVED', 'REJECTED', 'CANCELLED')",
            name="ck_workflow_run_state",
        ),
        CheckConstraint("current_step_number > 0", name="ck_workflow_run_positive_step"),
        CheckConstraint(
            "(state = 'ACTIVE' AND closed_at IS NULL) OR "
            "(state <> 'ACTIVE' AND closed_at IS NOT NULL)",
            name="ck_workflow_run_lifecycle",
        ),
        ForeignKeyConstraint(
            ["organization_id", "request_id", "requester_membership_id"],
            ["business_requests.organization_id", "business_requests.id", "business_requests.requester_membership_id"],
            name="fk_workflow_run_requester_request_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "workflow_version_id"],
            ["workflow_versions.organization_id", "workflow_versions.id"],
            name="fk_workflow_run_version_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_workflow_run_org_state_started", "organization_id", "state", "started_at"),
        Index("ix_workflow_run_requester_scope", "organization_id", "request_id", "requester_membership_id"),
        Index("ix_workflow_run_version_scope", "organization_id", "workflow_version_id"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_workflow_run_org", ondelete="RESTRICT"),
        nullable=False,
    )
    request_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    requester_membership_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    workflow_version_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    state: Mapped[str] = mapped_column(String(16), default="ACTIVE", nullable=False)
    current_step_number: Mapped[int] = mapped_column(nullable=False)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    request: Mapped[BusinessRequest] = relationship(
        primaryjoin=lambda: and_(
            WorkflowRun.organization_id == BusinessRequest.organization_id,
            foreign(WorkflowRun.request_id) == BusinessRequest.id,
            WorkflowRun.requester_membership_id == BusinessRequest.requester_membership_id,
        ),
        foreign_keys=lambda: [WorkflowRun.request_id],
    )
    workflow_version: Mapped[WorkflowVersion] = relationship(
        primaryjoin=lambda: and_(
            WorkflowRun.organization_id == WorkflowVersion.organization_id,
            foreign(WorkflowRun.workflow_version_id) == WorkflowVersion.id,
        ),
        foreign_keys=lambda: [WorkflowRun.workflow_version_id],
    )
    tasks: Mapped[list[ApprovalTask]] = relationship(
        back_populates="workflow_run",
        primaryjoin=lambda: and_(
            WorkflowRun.organization_id == ApprovalTask.organization_id,
            WorkflowRun.id == foreign(ApprovalTask.workflow_run_id),
            WorkflowRun.workflow_version_id == ApprovalTask.workflow_version_id,
            WorkflowRun.requester_membership_id == ApprovalTask.requester_membership_id,
        ),
        cascade="save-update, merge",
        order_by="ApprovalTask.created_at",
    )
    history: Mapped[list[WorkflowHistory]] = relationship(
        back_populates="workflow_run",
        primaryjoin=lambda: and_(
            WorkflowRun.organization_id == WorkflowHistory.organization_id,
            WorkflowRun.id == foreign(WorkflowHistory.workflow_run_id),
        ),
        cascade="save-update, merge",
        order_by="WorkflowHistory.sequence_number",
    )


class ApprovalTask(Base):
    """One pending decision for a specific ordered step in a workflow run."""

    __tablename__ = "approval_tasks"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "workflow_run_id", "step_id", name="uq_approval_task_run_step"
        ),
        UniqueConstraint(
            "organization_id", "id", "requester_membership_id",
            name="uq_approval_task_candidate_scope",
        ),
        UniqueConstraint("organization_id", "id", name="uq_approval_task_org_id"),
        UniqueConstraint(
            "organization_id", "workflow_run_id", "id",
            name="uq_approval_task_run_id_scope",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED', 'CANCELLED')",
            name="ck_approval_task_status",
        ),
        CheckConstraint(
            "(status = 'PENDING' AND decided_at IS NULL AND cancelled_at IS NULL) OR "
            "(status IN ('APPROVED', 'REJECTED') AND decided_at IS NOT NULL AND cancelled_at IS NULL) OR "
            "(status = 'CANCELLED' AND decided_at IS NULL AND cancelled_at IS NOT NULL)",
            name="ck_approval_task_lifecycle",
        ),
        ForeignKeyConstraint(
            ["organization_id", "workflow_run_id", "workflow_version_id", "requester_membership_id"],
            ["workflow_runs.organization_id", "workflow_runs.id", "workflow_runs.workflow_version_id", "workflow_runs.requester_membership_id"],
            name="fk_approval_task_run_version_requester_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "workflow_version_id", "step_id"],
            ["workflow_steps.organization_id", "workflow_steps.workflow_version_id", "workflow_steps.id"],
            name="fk_approval_task_step_same_version",
            ondelete="RESTRICT",
        ),
        Index("ix_approval_task_org_status_created", "organization_id", "status", "created_at"),
        Index("ix_approval_task_org_run", "organization_id", "workflow_run_id"),
        Index(
            "ix_approval_task_run_scope", "organization_id", "workflow_run_id",
            "workflow_version_id", "requester_membership_id",
        ),
        Index(
            "ix_approval_task_step_scope", "organization_id", "workflow_version_id", "step_id"
        ),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_approval_task_org", ondelete="RESTRICT"),
        nullable=False,
    )
    workflow_run_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    workflow_version_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    step_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    requester_membership_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="PENDING", nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    workflow_run: Mapped[WorkflowRun] = relationship(
        back_populates="tasks",
        primaryjoin=lambda: and_(
            ApprovalTask.organization_id == WorkflowRun.organization_id,
            foreign(ApprovalTask.workflow_run_id) == WorkflowRun.id,
            ApprovalTask.workflow_version_id == WorkflowRun.workflow_version_id,
            ApprovalTask.requester_membership_id == WorkflowRun.requester_membership_id,
        ),
        foreign_keys=lambda: [ApprovalTask.workflow_run_id],
    )
    step: Mapped[WorkflowStep] = relationship(
        primaryjoin=lambda: and_(
            ApprovalTask.organization_id == WorkflowStep.organization_id,
            ApprovalTask.workflow_version_id == WorkflowStep.workflow_version_id,
            foreign(ApprovalTask.step_id) == WorkflowStep.id,
        ),
        foreign_keys=lambda: [ApprovalTask.step_id],
    )
    candidates: Mapped[list[ApprovalTaskCandidate]] = relationship(
        back_populates="task",
        primaryjoin=lambda: and_(
            ApprovalTask.organization_id == ApprovalTaskCandidate.organization_id,
            ApprovalTask.id == foreign(ApprovalTaskCandidate.task_id),
            ApprovalTask.requester_membership_id == ApprovalTaskCandidate.requester_membership_id,
        ),
        cascade="save-update, merge",
    )
    decisions: Mapped[list[ApprovalDecision]] = relationship(
        back_populates="task",
        primaryjoin=lambda: and_(
            ApprovalTask.organization_id == ApprovalDecision.organization_id,
            ApprovalTask.id == foreign(ApprovalDecision.task_id),
        ),
        cascade="save-update, merge",
    )


class ApprovalTaskCandidate(Base):
    """Snapshot of eligible members when an approval task is opened."""

    __tablename__ = "approval_task_candidates"
    __table_args__ = (
        CheckConstraint(
            "membership_id <> requester_membership_id",
            name="ck_approval_candidate_not_requester",
        ),
        ForeignKeyConstraint(
            ["organization_id", "task_id", "requester_membership_id"],
            ["approval_tasks.organization_id", "approval_tasks.id", "approval_tasks.requester_membership_id"],
            name="fk_approval_candidate_task_requester_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_approval_candidate_membership_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_approval_candidate_org_member", "organization_id", "membership_id"),
        Index(
            "ix_approval_candidate_task_requester", "organization_id", "task_id",
            "requester_membership_id",
        ),
        TABLE_OPTIONS,
    )

    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_approval_candidate_org", ondelete="RESTRICT"),
        primary_key=True,
    )
    task_id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True)
    membership_id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True)
    requester_membership_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)

    task: Mapped[ApprovalTask] = relationship(
        back_populates="candidates",
        primaryjoin=lambda: and_(
            ApprovalTaskCandidate.organization_id == ApprovalTask.organization_id,
            foreign(ApprovalTaskCandidate.task_id) == ApprovalTask.id,
            ApprovalTaskCandidate.requester_membership_id == ApprovalTask.requester_membership_id,
        ),
        foreign_keys=lambda: [ApprovalTaskCandidate.task_id],
    )
    membership: Mapped[OrganizationMembership] = relationship(
        primaryjoin=lambda: and_(
            ApprovalTaskCandidate.organization_id == OrganizationMembership.organization_id,
            foreign(ApprovalTaskCandidate.membership_id) == OrganizationMembership.id,
        ),
        foreign_keys=lambda: [ApprovalTaskCandidate.membership_id],
    )


class ApprovalDecision(Base):
    """Append-only terminal decision by an eligible task candidate."""

    __tablename__ = "approval_decisions"
    __table_args__ = (
        UniqueConstraint("organization_id", "task_id", name="uq_approval_decision_task"),
        CheckConstraint("decision IN ('APPROVED', 'REJECTED')", name="ck_approval_decision_value"),
        ForeignKeyConstraint(
            ["organization_id", "task_id"],
            ["approval_tasks.organization_id", "approval_tasks.id"],
            name="fk_approval_decision_task_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "task_id", "actor_membership_id"],
            ["approval_task_candidates.organization_id", "approval_task_candidates.task_id", "approval_task_candidates.membership_id"],
            name="fk_approval_decision_candidate_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_approval_decision_org_actor", "organization_id", "actor_membership_id"),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_approval_decision_org", ondelete="RESTRICT"),
        nullable=False,
    )
    task_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    actor_membership_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)

    task: Mapped[ApprovalTask] = relationship(
        back_populates="decisions",
        primaryjoin=lambda: and_(
            ApprovalDecision.organization_id == ApprovalTask.organization_id,
            foreign(ApprovalDecision.task_id) == ApprovalTask.id,
        ),
        foreign_keys=lambda: [ApprovalDecision.task_id],
    )
    actor: Mapped[OrganizationMembership] = relationship(
        primaryjoin=lambda: and_(
            ApprovalDecision.organization_id == OrganizationMembership.organization_id,
            foreign(ApprovalDecision.actor_membership_id) == OrganizationMembership.id,
        ),
        foreign_keys=lambda: [ApprovalDecision.actor_membership_id],
    )


class WorkflowHistory(Base):
    """Append-only, minimized event history for a workflow run."""

    __tablename__ = "workflow_history"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "workflow_run_id", "sequence_number",
            name="uq_workflow_history_sequence",
        ),
        CheckConstraint(
            "event_type IN ('RUN_CREATED', 'TASK_CREATED', 'APPROVED', 'REJECTED', 'CANCELLED', 'COMPLETED')",
            name="ck_workflow_history_event_type",
        ),
        CheckConstraint("sequence_number > 0", name="ck_workflow_history_positive_sequence"),
        ForeignKeyConstraint(
            ["organization_id", "workflow_run_id"],
            ["workflow_runs.organization_id", "workflow_runs.id"],
            name="fk_workflow_history_run_same_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "workflow_run_id", "task_id"],
            ["approval_tasks.organization_id", "approval_tasks.workflow_run_id", "approval_tasks.id"],
            name="fk_workflow_history_task_same_run",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "actor_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_workflow_history_actor_same_org",
            ondelete="RESTRICT",
        ),
        Index("ix_workflow_history_org_run_time", "organization_id", "workflow_run_id", "created_at"),
        Index(
            "ix_workflow_history_org_run_task", "organization_id", "workflow_run_id", "task_id"
        ),
        Index(
            "ix_workflow_history_org_actor", "organization_id", "actor_membership_id"
        ),
        TABLE_OPTIONS,
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("organizations.id", name="fk_workflow_history_org", ondelete="RESTRICT"),
        nullable=False,
    )
    workflow_run_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    task_id: Mapped[UUID | None] = mapped_column(UUIDType)
    sequence_number: Mapped[int] = mapped_column(nullable=False)
    event_type: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_membership_id: Mapped[UUID | None] = mapped_column(UUIDType)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)

    workflow_run: Mapped[WorkflowRun] = relationship(
        back_populates="history",
        primaryjoin=lambda: and_(
            WorkflowHistory.organization_id == WorkflowRun.organization_id,
            foreign(WorkflowHistory.workflow_run_id) == WorkflowRun.id,
        ),
        foreign_keys=lambda: [WorkflowHistory.workflow_run_id],
    )
    task: Mapped[ApprovalTask | None] = relationship(
        primaryjoin=lambda: and_(
            WorkflowHistory.organization_id == ApprovalTask.organization_id,
            WorkflowHistory.workflow_run_id == ApprovalTask.workflow_run_id,
            foreign(WorkflowHistory.task_id) == ApprovalTask.id,
        ),
        foreign_keys=lambda: [WorkflowHistory.task_id],
    )


class ImmutablePublishedWorkflowError(ValueError):
    """Raised when application code mutates a published workflow version or step."""


class AppendOnlyWorkflowRecordError(ValueError):
    """Raised when application code changes a candidate snapshot or history record."""


def _persisted_version_status(session: Session, version_id: UUID) -> str | None:
    table = WorkflowVersion.__table__
    return session.connection().execute(
        select(table.c.status).where(table.c.id == version_id)
    ).scalar_one_or_none()


def _step_is_published(session: Session, step: WorkflowStep) -> bool:
    version = step.__dict__.get("workflow_version")
    if version is not None and version.status == "PUBLISHED":
        return True
    if not step.workflow_version_id:
        return False
    return _persisted_version_status(session, step.workflow_version_id) == "PUBLISHED"


@event.listens_for(Session, "before_flush")
def protect_workflow_records(session: Session, _ctx, _instances) -> None:
    """Enforce immutable versions/steps and append-only decision/history snapshots."""
    for version in (*session.dirty, *session.deleted):
        if not isinstance(version, WorkflowVersion) or not sa_inspect(version).persistent:
            continue
        if _persisted_version_status(session, version.id) == "PUBLISHED":
            raise ImmutablePublishedWorkflowError("Published workflow versions are immutable.")

    for step in (*session.new, *session.dirty, *session.deleted):
        if isinstance(step, WorkflowStep) and _step_is_published(session, step):
            raise ImmutablePublishedWorkflowError("Steps of a published workflow version are immutable.")

    for record in (*session.dirty, *session.deleted):
        if isinstance(record, (ApprovalDecision, WorkflowHistory, ApprovalTaskCandidate)):
            raise AppendOnlyWorkflowRecordError("Workflow decisions, history, and candidate snapshots are append-only.")

