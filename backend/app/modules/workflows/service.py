"""Tenant-scoped workflow configuration and submission initialization."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.database.types import utc_now
from app.modules.access.models import MembershipRole, Permission, Role, role_permissions
from app.modules.audit.service import write_audit_event
from app.modules.identity.models import User
from app.modules.notifications.service import create_notifications
from app.modules.organizations.models import (
    Department,
    DepartmentMembership,
    Organization,
    OrganizationMembership,
)
from app.modules.requests.models import (
    BusinessRequest,
    RequestStatusHistory,
    RequestTemplate,
    RequestType,
)
from app.modules.requests.visibility import get_visible_request
from app.modules.workflows.models import (
    APPROVER_PERMISSION_CODES,
    APPROVER_SCOPES,
    REJECTION_BEHAVIORS,
    ApprovalDecision,
    ApprovalTask,
    ApprovalTaskCandidate,
    WorkflowDefinition,
    WorkflowHistory,
    WorkflowRun,
    WorkflowStep,
    WorkflowVersion,
)

WORKFLOW_MANAGE_PERMISSION = "request_types.manage"


class WorkflowServiceError(Exception):
    """Expected workflow configuration or initialization error."""

    def __init__(self, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class WorkflowStepConfig:
    sequence_number: int
    label: str
    approver_permission_code: str
    approver_scope: str
    department_id: UUID | None = None
    rejection_behavior: str = "REJECT_REQUEST"


@dataclass(frozen=True)
class WorkflowInitialization:
    run: WorkflowRun | None
    department_id: UUID | None


def _require_workflow_manager(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
) -> None:
    """Revalidate tenant context and its existing workflow-management permission."""
    if organization.status != "active" or not organization.is_active:
        raise WorkflowServiceError("Organization is not active.", status_code=403)
    valid_membership = db.scalar(
        select(OrganizationMembership.id)
        .join(Organization, Organization.id == OrganizationMembership.organization_id)
        .join(User, User.id == OrganizationMembership.user_id)
        .where(
            Organization.id == organization.id,
            OrganizationMembership.id == membership.id,
            OrganizationMembership.organization_id == organization.id,
            OrganizationMembership.user_id == actor.id,
            OrganizationMembership.status == "active",
            User.is_active.is_(True),
            Organization.status == "active",
            Organization.is_active.is_(True),
        )
    )
    if valid_membership is None:
        raise WorkflowServiceError("Active organization membership is required.", status_code=403)
    granted = db.scalar(
        select(Permission.id)
        .join(Role.permissions)
        .join(MembershipRole, MembershipRole.role_id == Role.id)
        .where(
            MembershipRole.organization_id == organization.id,
            MembershipRole.membership_id == membership.id,
            Role.organization_id == organization.id,
            Role.is_active.is_(True),
            Permission.code == WORKFLOW_MANAGE_PERMISSION,
        )
    )
    if granted is None:
        raise WorkflowServiceError(
            "The request_types.manage permission is required to manage workflows.",
            status_code=403,
        )


def _record_audit(
    db: Session,
    *,
    actor: User,
    organization_id: UUID,
    action: str,
    entity_type: str,
    entity_id: UUID,
    status: str | None = None,
    request_id: UUID | None = None,
) -> None:
    metadata: dict[str, str] = {}
    if status is not None:
        metadata["status"] = status
    if request_id is not None:
        metadata["request_id"] = str(request_id)
    write_audit_event(
        db, actor, organization_id, action, entity_type, entity_id, metadata or None
    )


def _commit(db: Session, message: str) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise WorkflowServiceError(message) from None


def _active_department_ids(
    db: Session, *, organization_id: UUID, membership_id: UUID, lock: bool = False
) -> list[UUID]:
    statement = (
        select(DepartmentMembership.department_id)
        .join(
            Department,
            (Department.organization_id == DepartmentMembership.organization_id)
            & (Department.id == DepartmentMembership.department_id),
        )
        .where(
            DepartmentMembership.organization_id == organization_id,
            DepartmentMembership.membership_id == membership_id,
            Department.is_active.is_(True),
        )
        .order_by(DepartmentMembership.department_id)
    )
    if lock:
        statement = statement.with_for_update()
    return list(db.scalars(statement).all())


def _get_definition(
    db: Session, *, organization_id: UUID, definition_id: UUID, lock: bool = False
) -> WorkflowDefinition | None:
    statement = select(WorkflowDefinition).where(
        WorkflowDefinition.organization_id == organization_id,
        WorkflowDefinition.id == definition_id,
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return db.scalar(statement)


def create_workflow_definition(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    request_type_id: UUID,
    code: str,
    name: str,
) -> WorkflowDefinition:
    _require_workflow_manager(
        db, organization=organization, membership=membership, actor=actor
    )
    request_type = db.scalar(
        select(RequestType).where(
            RequestType.organization_id == organization.id,
            RequestType.id == request_type_id,
            RequestType.is_active.is_(True),
        )
    )
    if request_type is None:
        raise WorkflowServiceError("Active request type not found.", status_code=404)
    if not code.strip() or len(code.strip()) > 80 or not name.strip() or len(name.strip()) > 150:
        raise WorkflowServiceError("Workflow code and name are required and must fit their limits.", status_code=422)
    definition = WorkflowDefinition(
        organization_id=organization.id,
        request_type_id=request_type.id,
        code=code.strip(),
        name=name.strip(),
        is_active=True,
    )
    db.add(definition)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise WorkflowServiceError(
            "A workflow already exists for this request type or uses this code."
        ) from None
    _record_audit(
        db, actor=actor, organization_id=organization.id,
        action="workflow.definition.created", entity_type="workflow_definition",
        entity_id=definition.id,
    )
    _commit(db, "Workflow definition conflicts with existing organization data.")
    return definition


def update_workflow_definition(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    definition_id: UUID,
    name: str | None = None,
    is_active: bool | None = None,
) -> WorkflowDefinition:
    _require_workflow_manager(
        db, organization=organization, membership=membership, actor=actor
    )
    definition = _get_definition(
        db, organization_id=organization.id, definition_id=definition_id, lock=True
    )
    if definition is None:
        raise WorkflowServiceError("Workflow definition not found.", status_code=404)
    if name is not None:
        if not name.strip() or len(name.strip()) > 150:
            raise WorkflowServiceError("Workflow name must contain 1 to 150 characters.", status_code=422)
        definition.name = name.strip()
    if is_active is not None:
        definition.is_active = is_active
    _record_audit(
        db, actor=actor, organization_id=organization.id,
        action="workflow.definition.updated", entity_type="workflow_definition",
        entity_id=definition.id, status="active" if definition.is_active else "inactive",
    )
    _commit(db, "Workflow definition update conflicted with another operation.")
    return definition


def list_workflow_definitions(
    db: Session,
    *,
    organization_id: UUID,
    request_type_id: UUID | None = None,
    include_inactive: bool = False,
) -> list[WorkflowDefinition]:
    statement = select(WorkflowDefinition).where(
        WorkflowDefinition.organization_id == organization_id
    )
    if request_type_id is not None:
        statement = statement.where(WorkflowDefinition.request_type_id == request_type_id)
    if not include_inactive:
        statement = statement.where(WorkflowDefinition.is_active.is_(True))
    return list(
        db.scalars(statement.order_by(WorkflowDefinition.created_at, WorkflowDefinition.id)).all()
    )


def get_workflow_definition(
    db: Session, *, organization_id: UUID, definition_id: UUID
) -> WorkflowDefinition | None:
    return db.scalar(
        select(WorkflowDefinition)
        .options(
            selectinload(WorkflowDefinition.versions).selectinload(WorkflowVersion.steps)
        )
        .where(
            WorkflowDefinition.organization_id == organization_id,
            WorkflowDefinition.id == definition_id,
        )
    )


def create_workflow_version(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    definition_id: UUID,
) -> WorkflowVersion:
    _require_workflow_manager(
        db, organization=organization, membership=membership, actor=actor
    )
    definition = _get_definition(
        db, organization_id=organization.id, definition_id=definition_id, lock=True
    )
    if definition is None:
        raise WorkflowServiceError("Workflow definition not found.", status_code=404)
    if not definition.is_active:
        raise WorkflowServiceError("Cannot version an inactive workflow definition.")
    current = db.scalar(
        select(func.max(WorkflowVersion.version_number)).where(
            WorkflowVersion.organization_id == organization.id,
            WorkflowVersion.workflow_definition_id == definition.id,
        )
    ) or 0
    version = WorkflowVersion(
        organization_id=organization.id,
        workflow_definition_id=definition.id,
        version_number=current + 1,
        status="DRAFT",
        created_by_membership_id=membership.id,
    )
    db.add(version)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise WorkflowServiceError("Workflow version creation conflicted; retry the operation.") from None
    _record_audit(
        db, actor=actor, organization_id=organization.id,
        action="workflow.version.created", entity_type="workflow_version",
        entity_id=version.id, status="DRAFT",
    )
    _commit(db, "Workflow version creation conflicted with another operation.")
    return version


def _validate_step_configs(
    db: Session, *, organization_id: UUID, steps: Iterable[WorkflowStepConfig]
) -> list[WorkflowStepConfig]:
    configured = sorted(list(steps), key=lambda item: item.sequence_number)
    if not configured:
        raise WorkflowServiceError("A workflow must contain at least one approval step.", status_code=422)
    if [item.sequence_number for item in configured] != list(range(1, len(configured) + 1)):
        raise WorkflowServiceError("Workflow step sequence numbers must be unique and contiguous from 1.", status_code=422)
    for item in configured:
        if not item.label.strip() or len(item.label.strip()) > 150:
            raise WorkflowServiceError("Workflow step labels must contain 1 to 150 characters.", status_code=422)
        if item.approver_permission_code not in APPROVER_PERMISSION_CODES:
            raise WorkflowServiceError("Unsupported workflow approver permission.", status_code=422)
        expected_scope = (
            "REQUEST_DEPARTMENT"
            if item.approver_permission_code == "approvals.approve.department"
            else "ORGANIZATION"
        )
        if item.approver_scope not in APPROVER_SCOPES or item.approver_scope != expected_scope:
            raise WorkflowServiceError("Approver permission and scope do not match.", status_code=422)
        if item.rejection_behavior not in REJECTION_BEHAVIORS:
            raise WorkflowServiceError("Unsupported workflow rejection behavior.", status_code=422)
        if item.rejection_behavior != "REJECT_REQUEST":
            raise WorkflowServiceError(
                "RETURN_TO_REQUESTER is not currently supported; use REJECT_REQUEST.",
                status_code=422,
            )
        if item.approver_scope != "REQUEST_DEPARTMENT" and item.department_id is not None:
            raise WorkflowServiceError("Only department-scoped steps may specify a department.", status_code=422)
        if item.department_id is not None:
            department = db.scalar(
                select(Department.id).where(
                    Department.organization_id == organization_id,
                    Department.id == item.department_id,
                    Department.is_active.is_(True),
                )
            )
            if department is None:
                raise WorkflowServiceError("Workflow department is unavailable in this organization.", status_code=422)
        permission = db.scalar(
            select(Permission.id).where(Permission.code == item.approver_permission_code)
        )
        if permission is None:
            raise WorkflowServiceError("Workflow approver permission is not installed.", status_code=409)
    return configured


def configure_workflow_steps(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    version_id: UUID,
    steps: Iterable[WorkflowStepConfig],
) -> list[WorkflowStep]:
    _require_workflow_manager(
        db, organization=organization, membership=membership, actor=actor
    )
    version = db.scalar(
        select(WorkflowVersion)
        .where(
            WorkflowVersion.organization_id == organization.id,
            WorkflowVersion.id == version_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if version is None:
        raise WorkflowServiceError("Workflow version not found.", status_code=404)
    if version.status != "DRAFT" or version.published_at is not None:
        raise WorkflowServiceError("Published workflow versions cannot be modified.")
    configs = _validate_step_configs(db, organization_id=organization.id, steps=steps)
    for old_step in list(version.steps):
        db.delete(old_step)
    # Flush removals before adding reused sequence numbers; this avoids a
    # transient unique-key collision on databases that insert before deleting.
    db.flush()
    created = [
        WorkflowStep(
            organization_id=organization.id,
            workflow_version_id=version.id,
            sequence_number=config.sequence_number,
            label=config.label.strip(),
            approver_permission_code=config.approver_permission_code,
            approver_scope=config.approver_scope,
            department_id=config.department_id,
            rejection_behavior=config.rejection_behavior,
        )
        for config in configs
    ]
    db.add_all(created)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise WorkflowServiceError("Workflow step configuration conflicts with existing data.") from None
    _record_audit(
        db, actor=actor, organization_id=organization.id,
        action="workflow.steps.configured", entity_type="workflow_version",
        entity_id=version.id, status="DRAFT",
    )
    _commit(db, "Workflow step configuration conflicted with another operation.")
    return created


def publish_workflow_version(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    version_id: UUID,
) -> WorkflowVersion:
    _require_workflow_manager(
        db, organization=organization, membership=membership, actor=actor
    )
    version = db.scalar(
        select(WorkflowVersion)
        .where(
            WorkflowVersion.organization_id == organization.id,
            WorkflowVersion.id == version_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if version is None:
        raise WorkflowServiceError("Workflow version not found.", status_code=404)
    if version.status != "DRAFT" or version.published_at is not None:
        raise WorkflowServiceError("Only a draft workflow version can be published.")
    definition = _get_definition(
        db, organization_id=organization.id,
        definition_id=version.workflow_definition_id, lock=True,
    )
    if definition is None or not definition.is_active:
        raise WorkflowServiceError("An active workflow definition is required for publishing.")
    steps = list(db.scalars(
        select(WorkflowStep)
        .where(
            WorkflowStep.organization_id == organization.id,
            WorkflowStep.workflow_version_id == version.id,
        )
        .order_by(WorkflowStep.sequence_number)
    ).all())
    configs = [
        WorkflowStepConfig(
            sequence_number=step.sequence_number,
            label=step.label,
            approver_permission_code=step.approver_permission_code,
            approver_scope=step.approver_scope,
            department_id=step.department_id,
            rejection_behavior=step.rejection_behavior,
        )
        for step in steps
    ]
    _validate_step_configs(db, organization_id=organization.id, steps=configs)
    version.status = "PUBLISHED"
    version.published_at = utc_now()
    _record_audit(
        db, actor=actor, organization_id=organization.id,
        action="workflow.version.published", entity_type="workflow_version",
        entity_id=version.id, status="PUBLISHED",
    )
    _commit(db, "Workflow version publication conflicted with another operation.")
    return version


def resolve_published_workflow(
    db: Session, *, organization_id: UUID, request_type_id: UUID
) -> WorkflowVersion | None:
    """Resolve the latest published workflow, tenant-scoped to the request type."""
    request_type = db.scalar(
        select(RequestType).where(
            RequestType.organization_id == organization_id,
            RequestType.id == request_type_id,
        )
    )
    if request_type is None:
        raise WorkflowServiceError("Request type not found.", status_code=404)
    if not request_type.approval_required:
        return None
    definition = db.scalar(
        select(WorkflowDefinition).where(
            WorkflowDefinition.organization_id == organization_id,
            WorkflowDefinition.request_type_id == request_type.id,
            WorkflowDefinition.is_active.is_(True),
        ).with_for_update()
    )
    if definition is None:
        raise WorkflowServiceError("This request type requires approval but has no active workflow.")
    version = db.scalar(
        select(WorkflowVersion)
        .where(
            WorkflowVersion.organization_id == organization_id,
            WorkflowVersion.workflow_definition_id == definition.id,
            WorkflowVersion.status == "PUBLISHED",
        )
        .order_by(WorkflowVersion.version_number.desc())
        .limit(1)
        .with_for_update()
    )
    if version is None:
        raise WorkflowServiceError("This request type requires approval but has no published workflow.")
    return version


def _eligible_candidate_ids(
    db: Session,
    *,
    organization_id: UUID,
    requester_membership_id: UUID,
    step: WorkflowStep,
    department_id: UUID | None,
) -> list[UUID]:
    statement = (
        select(OrganizationMembership.id)
        .join(User, User.id == OrganizationMembership.user_id)
        .join(
            MembershipRole,
            (MembershipRole.organization_id == OrganizationMembership.organization_id)
            & (MembershipRole.membership_id == OrganizationMembership.id),
        )
        .join(
            Role,
            (Role.organization_id == MembershipRole.organization_id)
            & (Role.id == MembershipRole.role_id),
        )
        .join(Role.permissions)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.status == "active",
            OrganizationMembership.id != requester_membership_id,
            User.is_active.is_(True),
            Role.is_active.is_(True),
            Permission.code == step.approver_permission_code,
        )
        .order_by(OrganizationMembership.id)
    )
    if step.approver_scope == "REQUEST_DEPARTMENT":
        if department_id is None:
            raise WorkflowServiceError("A request department is required for department approval.")
        if step.department_id is not None and step.department_id != department_id:
            raise WorkflowServiceError("The workflow step does not match the request department.")
        statement = statement.join(
            DepartmentMembership,
            (DepartmentMembership.organization_id == OrganizationMembership.organization_id)
            & (DepartmentMembership.membership_id == OrganizationMembership.id),
        ).join(
            Department,
            (Department.organization_id == DepartmentMembership.organization_id)
            & (Department.id == DepartmentMembership.department_id),
        ).where(
            DepartmentMembership.department_id == department_id,
            Department.organization_id == organization_id,
            Department.id == department_id,
            Department.is_active.is_(True),
        )
    return list(dict.fromkeys(db.scalars(statement).all()))


def initialize_workflow_for_submission(
    db: Session,
    *,
    organization_id: UUID,
    request_id: UUID,
    requester_membership_id: UUID,
    actor: User,
) -> WorkflowInitialization:
    """Queue run, first task, candidates and history in the request transaction."""
    request = db.scalar(
        select(BusinessRequest)
        .where(
            BusinessRequest.organization_id == organization_id,
            BusinessRequest.id == request_id,
            BusinessRequest.requester_membership_id == requester_membership_id,
        )
        .with_for_update()
    )
    if request is None:
        raise WorkflowServiceError("Request not found.", status_code=404)
    if db.scalar(
        select(WorkflowRun.id).where(
            WorkflowRun.organization_id == organization_id,
            WorkflowRun.request_id == request.id,
        )
    ) is not None:
        raise WorkflowServiceError("A workflow run already exists for this request.")

    request_type = db.scalar(
        select(RequestType)
        .join(
            RequestTemplate,
            (RequestTemplate.organization_id == RequestType.organization_id)
            & (RequestTemplate.request_type_id == RequestType.id),
        )
        .where(
            RequestType.organization_id == organization_id,
            RequestTemplate.id == request.template_id,
            RequestType.is_active.is_(True),
            RequestTemplate.is_active.is_(True),
        )
    )
    if request_type is None:
        raise WorkflowServiceError("The request type or template is no longer active.")
    version = resolve_published_workflow(
        db, organization_id=organization_id, request_type_id=request_type.id
    )
    if version is None:
        return WorkflowInitialization(run=None, department_id=request.department_id)

    steps = list(db.scalars(
        select(WorkflowStep)
        .where(
            WorkflowStep.organization_id == organization_id,
            WorkflowStep.workflow_version_id == version.id,
        )
        .order_by(WorkflowStep.sequence_number)
    ).all())
    if not steps:
        raise WorkflowServiceError("Published workflow has no approval steps.")

    department_id = request.department_id
    if any(step.approver_scope == "REQUEST_DEPARTMENT" for step in steps):
        assignments = _active_department_ids(
            db, organization_id=organization_id,
            membership_id=requester_membership_id, lock=True,
        )
        if not assignments:
            raise WorkflowServiceError(
                "An active department assignment is required for this approval workflow.",
                status_code=422,
            )
        if len(assignments) == 1:
            department_id = assignments[0]
        elif department_id not in assignments:
            raise WorkflowServiceError(
                "Select one of your active departments before submitting this request.",
                status_code=422,
            )
        request.department_id = department_id

    first_step = steps[0]
    candidates = _eligible_candidate_ids(
        db, organization_id=organization_id,
        requester_membership_id=requester_membership_id,
        step=first_step, department_id=department_id,
    )
    if not candidates:
        raise WorkflowServiceError("No eligible approvers are configured for the first workflow step.")

    run = WorkflowRun(
        organization_id=organization_id,
        request_id=request.id,
        requester_membership_id=requester_membership_id,
        workflow_version_id=version.id,
        state="ACTIVE",
        current_step_number=first_step.sequence_number,
        started_at=utc_now(),
    )
    db.add(run)
    db.flush()
    task = ApprovalTask(
        organization_id=organization_id,
        workflow_run_id=run.id,
        workflow_version_id=version.id,
        step_id=first_step.id,
        requester_membership_id=requester_membership_id,
        status="PENDING",
        created_at=utc_now(),
    )
    db.add(task)
    db.flush()
    db.add_all([
        ApprovalTaskCandidate(
            organization_id=organization_id,
            task_id=task.id,
            membership_id=candidate_id,
            requester_membership_id=requester_membership_id,
        )
        for candidate_id in candidates
    ])
    now = utc_now()
    db.add_all([
        WorkflowHistory(
            organization_id=organization_id,
            workflow_run_id=run.id,
            task_id=None,
            sequence_number=1,
            event_type="RUN_CREATED",
            actor_membership_id=requester_membership_id,
            created_at=now,
        ),
        WorkflowHistory(
            organization_id=organization_id,
            workflow_run_id=run.id,
            task_id=task.id,
            sequence_number=2,
            event_type="TASK_CREATED",
            actor_membership_id=requester_membership_id,
            created_at=now,
        ),
    ])
    _record_audit(
        db, actor=actor, organization_id=organization_id,
        action="workflow.run.created", entity_type="workflow_run",
        entity_id=run.id, status="ACTIVE", request_id=request.id,
    )
    create_notifications(
        db,
        organization_id=organization_id,
        recipient_membership_ids=candidates,
        event_type="APPROVAL_TASK_ASSIGNED",
        title="Approval task assigned",
        message=f"Approval required for '{request.title}' ({first_step.label}).",
        request_id=request.id,
        task_id=task.id,
    )
    return WorkflowInitialization(run=run, department_id=department_id)


def _require_active_member(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    lock: bool = False,
) -> None:
    # Decision lock order is request -> run -> task -> organization -> member
    # -> user -> current role grants -> department assignment/department.
    # Organization administration that changes member state already locks
    # organization before membership; it never locks request/run/task rows.
    org_statement = select(Organization.id).where(
        Organization.id == organization.id,
        Organization.status == "active",
        Organization.is_active.is_(True),
    )
    if lock:
        # Shared current reads prevent concurrent deactivation without
        # serializing otherwise independent approval decisions in this tenant.
        org_statement = org_statement.with_for_update(read=True)
    active_org = db.scalar(org_statement)
    if active_org is None:
        raise WorkflowServiceError("Organization is not active.", status_code=403)
    member_statement = select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization.id,
        OrganizationMembership.id == membership.id,
        OrganizationMembership.user_id == actor.id,
        OrganizationMembership.status == "active",
    )
    if lock:
        member_statement = member_statement.with_for_update(read=True).execution_options(
            populate_existing=True
        )
    active_membership = db.scalar(member_statement)
    if membership.organization_id != organization.id or active_membership is None:
        raise WorkflowServiceError("Active organization membership is required.", status_code=403)
    user_statement = select(User.id).where(
        User.id == actor.id,
        User.is_active.is_(True),
    )
    if lock:
        user_statement = user_statement.with_for_update(read=True)
    if db.scalar(user_statement) is None:
        raise WorkflowServiceError("Active organization membership is required.", status_code=403)


def _eligible_pending_task_statement(
    *, organization_id: UUID, membership_id: UUID
):
    department_assignment = exists(
        select(DepartmentMembership.membership_id)
        .join(
            Department,
            (Department.organization_id == DepartmentMembership.organization_id)
            & (Department.id == DepartmentMembership.department_id),
        )
        .where(
            DepartmentMembership.organization_id == organization_id,
            DepartmentMembership.membership_id == membership_id,
            DepartmentMembership.department_id == BusinessRequest.department_id,
            Department.is_active.is_(True),
        )
    )
    return (
        select(ApprovalTask)
        .join(
            WorkflowRun,
            (WorkflowRun.organization_id == ApprovalTask.organization_id)
            & (WorkflowRun.id == ApprovalTask.workflow_run_id),
        )
        .join(
            BusinessRequest,
            (BusinessRequest.organization_id == WorkflowRun.organization_id)
            & (BusinessRequest.id == WorkflowRun.request_id)
            & (BusinessRequest.requester_membership_id == WorkflowRun.requester_membership_id),
        )
        .join(
            WorkflowStep,
            (WorkflowStep.organization_id == ApprovalTask.organization_id)
            & (WorkflowStep.workflow_version_id == ApprovalTask.workflow_version_id)
            & (WorkflowStep.id == ApprovalTask.step_id),
        )
        .join(
            ApprovalTaskCandidate,
            (ApprovalTaskCandidate.organization_id == ApprovalTask.organization_id)
            & (ApprovalTaskCandidate.task_id == ApprovalTask.id)
            & (ApprovalTaskCandidate.membership_id == membership_id)
            & (ApprovalTaskCandidate.requester_membership_id == ApprovalTask.requester_membership_id),
        )
        .join(
            OrganizationMembership,
            (OrganizationMembership.organization_id == ApprovalTaskCandidate.organization_id)
            & (OrganizationMembership.id == ApprovalTaskCandidate.membership_id),
        )
        .join(User, User.id == OrganizationMembership.user_id)
        .join(
            MembershipRole,
            (MembershipRole.organization_id == OrganizationMembership.organization_id)
            & (MembershipRole.membership_id == OrganizationMembership.id),
        )
        .join(
            Role,
            (Role.organization_id == MembershipRole.organization_id)
            & (Role.id == MembershipRole.role_id),
        )
        .join(Role.permissions)
        .where(
            ApprovalTask.organization_id == organization_id,
            ApprovalTask.status == "PENDING",
            WorkflowRun.state == "ACTIVE",
            WorkflowRun.current_step_number == WorkflowStep.sequence_number,
            BusinessRequest.status == "SUBMITTED",
            BusinessRequest.requester_membership_id != membership_id,
            OrganizationMembership.status == "active",
            User.is_active.is_(True),
            Role.is_active.is_(True),
            Permission.code == WorkflowStep.approver_permission_code,
            or_(
                WorkflowStep.approver_scope == "ORGANIZATION",
                and_(
                    WorkflowStep.approver_scope == "REQUEST_DEPARTMENT",
                    BusinessRequest.department_id.is_not(None),
                    or_(
                        WorkflowStep.department_id.is_(None),
                        WorkflowStep.department_id == BusinessRequest.department_id,
                    ),
                    department_assignment,
                ),
            ),
        )
    )


def list_pending_approval_tasks(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    limit: int = 50,
    offset: int = 0,
) -> list[ApprovalTask]:
    _require_active_member(
        db, organization=organization, membership=membership, actor=actor
    )
    if not 1 <= limit <= 100 or offset < 0:
        raise WorkflowServiceError("Invalid task pagination values.", status_code=422)
    statement = (
        _eligible_pending_task_statement(
            organization_id=organization.id, membership_id=membership.id
        )
        .order_by(ApprovalTask.created_at, ApprovalTask.id)
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(statement).all())


def count_pending_approval_tasks(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
) -> int:
    _require_active_member(
        db, organization=organization, membership=membership, actor=actor
    )
    eligible = _eligible_pending_task_statement(
        organization_id=organization.id, membership_id=membership.id
    ).subquery()
    return int(db.scalar(select(func.count()).select_from(eligible)) or 0)


def get_pending_approval_task(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    task_id: UUID,
) -> ApprovalTask:
    _require_active_member(
        db, organization=organization, membership=membership, actor=actor
    )
    task = db.scalar(
        _eligible_pending_task_statement(
            organization_id=organization.id, membership_id=membership.id
        ).where(ApprovalTask.id == task_id)
    )
    if task is None:
        raise WorkflowServiceError("Approval task not found.", status_code=404)
    return task


def _locked_decision_context(
    db: Session,
    *,
    organization_id: UUID,
    task_id: UUID,
) -> tuple[BusinessRequest, WorkflowRun, ApprovalTask, WorkflowStep]:
    request_id = db.scalar(
        select(WorkflowRun.request_id)
        .join(
            ApprovalTask,
            (ApprovalTask.organization_id == WorkflowRun.organization_id)
            & (ApprovalTask.workflow_run_id == WorkflowRun.id),
        )
        .where(
            WorkflowRun.organization_id == organization_id,
            ApprovalTask.organization_id == organization_id,
            ApprovalTask.id == task_id,
        )
    )
    if request_id is None:
        raise WorkflowServiceError("Approval task not found.", status_code=404)
    request = db.scalar(
        select(BusinessRequest)
        .where(
            BusinessRequest.organization_id == organization_id,
            BusinessRequest.id == request_id,
        )
        .with_for_update()
    )
    if request is None:
        raise WorkflowServiceError("Approval task not found.", status_code=404)
    run = db.scalar(
        select(WorkflowRun)
        .where(
            WorkflowRun.organization_id == organization_id,
            WorkflowRun.request_id == request.id,
        )
        .with_for_update()
    )
    task = None
    if run is not None:
        task = db.scalar(
            select(ApprovalTask)
            .where(
                ApprovalTask.organization_id == organization_id,
                ApprovalTask.workflow_run_id == run.id,
                ApprovalTask.id == task_id,
            )
            .with_for_update(read=True)
        )
    if run is None or task is None:
        raise WorkflowServiceError("Approval task not found.", status_code=404)
    step = db.scalar(
        select(WorkflowStep).where(
            WorkflowStep.organization_id == organization_id,
            WorkflowStep.workflow_version_id == task.workflow_version_id,
            WorkflowStep.id == task.step_id,
        )
    )
    if step is None:
        raise WorkflowServiceError("Approval task configuration is unavailable.")
    return request, run, task, step


def _append_workflow_history(
    db: Session,
    *,
    organization_id: UUID,
    run_id: UUID,
    task_id: UUID | None,
    event_type: str,
    actor_membership_id: UUID | None,
) -> None:
    sequence = (
        db.scalar(
            select(func.max(WorkflowHistory.sequence_number)).where(
                WorkflowHistory.organization_id == organization_id,
                WorkflowHistory.workflow_run_id == run_id,
            )
        )
        or 0
    ) + 1
    db.add(
        WorkflowHistory(
            organization_id=organization_id,
            workflow_run_id=run_id,
            task_id=task_id,
            sequence_number=sequence,
            event_type=event_type,
            actor_membership_id=actor_membership_id,
            created_at=utc_now(),
        )
    )
    db.flush()


def _append_request_status(
    db: Session,
    *,
    request: BusinessRequest,
    actor_membership_id: UUID,
    new_status: str,
) -> None:
    sequence = (
        db.scalar(
            select(func.max(RequestStatusHistory.sequence_number)).where(
                RequestStatusHistory.organization_id == request.organization_id,
                RequestStatusHistory.request_id == request.id,
            )
        )
        or 0
    ) + 1
    db.add(
        RequestStatusHistory(
            organization_id=request.organization_id,
            request_id=request.id,
            sequence_number=sequence,
            from_status=request.status,
            to_status=new_status,
            actor_membership_id=actor_membership_id,
            reason=None,
        )
    )
    request.status = new_status


def _current_candidate_is_eligible(
    db: Session,
    *,
    organization_id: UUID,
    membership_id: UUID,
    requester_membership_id: UUID,
    task_id: UUID,
    step: WorkflowStep,
    department_id: UUID | None,
) -> bool:
    """Revalidate a snapshotted candidate using InnoDB current locking reads.

    The caller already holds request -> run -> task locks and has locked the
    organization, membership, and user. Remaining order is membership-role
    assignments -> active roles -> role-permission grants -> department ->
    department assignment -> immutable task-candidate snapshot. Administration
    paths lock organization before membership; role/department writers do not
    later acquire request/run/task locks, so they cannot form a lock cycle.
    """
    if membership_id == requester_membership_id:
        return False

    permission_id = db.scalar(
        select(Permission.id).where(Permission.code == step.approver_permission_code)
    )
    if permission_id is None:
        return False
    role_ids = list(
        db.scalars(
            select(MembershipRole.role_id)
            .where(
                MembershipRole.organization_id == organization_id,
                MembershipRole.membership_id == membership_id,
            )
            .order_by(MembershipRole.role_id)
            .with_for_update(read=True)
        ).all()
    )
    if not role_ids:
        return False
    active_role_ids = list(
        db.scalars(
            select(Role.id)
            .where(
                Role.organization_id == organization_id,
                Role.id.in_(role_ids),
                Role.is_active.is_(True),
            )
            .order_by(Role.id)
            .with_for_update(read=True)
        ).all()
    )
    if not active_role_ids:
        return False
    grant = db.scalar(
        select(role_permissions.c.role_id)
        .where(
            role_permissions.c.role_id.in_(active_role_ids),
            role_permissions.c.permission_id == permission_id,
        )
        .order_by(role_permissions.c.role_id)
        .limit(1)
        .with_for_update(read=True)
    )
    if grant is None:
        return False

    if step.approver_scope == "REQUEST_DEPARTMENT":
        if department_id is None or (
            step.department_id is not None and step.department_id != department_id
        ):
            return False
        department = db.scalar(
            select(Department.id)
            .where(
                Department.organization_id == organization_id,
                Department.id == department_id,
                Department.is_active.is_(True),
            )
            .with_for_update(read=True)
        )
        if department is None:
            return False
        assignment = db.scalar(
            select(DepartmentMembership.membership_id)
            .where(
                DepartmentMembership.organization_id == organization_id,
                DepartmentMembership.department_id == department_id,
                DepartmentMembership.membership_id == membership_id,
            )
            .with_for_update(read=True)
        )
        if assignment is None:
            return False

    snapshot = db.scalar(
        select(ApprovalTaskCandidate.membership_id)
        .where(
            ApprovalTaskCandidate.organization_id == organization_id,
            ApprovalTaskCandidate.task_id == task_id,
            ApprovalTaskCandidate.membership_id == membership_id,
            ApprovalTaskCandidate.requester_membership_id == requester_membership_id,
        )
        .with_for_update(read=True)
    )
    return snapshot is not None


def _apply_task_decision(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    task_id: UUID,
    decision: str,
) -> ApprovalTask:
    try:
        request, run, task, step = _locked_decision_context(
            db, organization_id=organization.id, task_id=task_id
        )
        # Acquire current authorization reads only after the required
        # request -> run -> task locks, so concurrent revocation is observed
        # without reversing the organization -> membership admin lock order.
        _require_active_member(
            db, organization=organization, membership=membership, actor=actor,
            lock=True,
        )
        if (
            request.status != "SUBMITTED"
            or run.state != "ACTIVE"
            or run.current_step_number != step.sequence_number
            or task.status != "PENDING"
        ):
            raise WorkflowServiceError("Approval task is no longer pending.")
        if membership.id == run.requester_membership_id:
            raise WorkflowServiceError("Requesters cannot approve their own requests.", status_code=403)
        eligible = _current_candidate_is_eligible(
            db,
            organization_id=organization.id,
            membership_id=membership.id,
            requester_membership_id=run.requester_membership_id,
            task_id=task.id,
            step=step,
            department_id=request.department_id,
        )
        if not eligible:
            raise WorkflowServiceError("This member is not currently eligible to decide this task.", status_code=403)

        now = utc_now()
        result = db.execute(
            update(ApprovalTask)
            .where(
                ApprovalTask.organization_id == organization.id,
                ApprovalTask.id == task.id,
                ApprovalTask.status == "PENDING",
            )
            .values(status=decision, decided_at=now)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise WorkflowServiceError("Approval task was decided concurrently.")
        db.add(
            ApprovalDecision(
                organization_id=organization.id,
                task_id=task.id,
                actor_membership_id=membership.id,
                decision=decision,
                decided_at=now,
            )
        )
        _append_workflow_history(
            db, organization_id=organization.id, run_id=run.id, task_id=task.id,
            event_type=decision, actor_membership_id=membership.id,
        )
        _record_audit(
            db, actor=actor, organization_id=organization.id,
            action=f"workflow.task.{decision.lower()}", entity_type="approval_task",
            entity_id=task.id, status=decision, request_id=request.id,
        )

        if decision == "REJECTED":
            run.state = "REJECTED"
            run.closed_at = now
            status_result = db.execute(
                update(BusinessRequest)
                .where(
                    BusinessRequest.organization_id == organization.id,
                    BusinessRequest.id == request.id,
                    BusinessRequest.status == "SUBMITTED",
                )
                .values(status="REJECTED", closed_at=now, updated_at=now)
                .execution_options(synchronize_session=False)
            )
            if status_result.rowcount != 1:
                raise WorkflowServiceError("Request status changed concurrently.")
            _append_request_status(
                db, request=request, actor_membership_id=membership.id, new_status="REJECTED"
            )
            request.closed_at = now
            request.updated_at = now
            _append_workflow_history(
                db, organization_id=organization.id, run_id=run.id, task_id=None,
                event_type="REJECTED", actor_membership_id=membership.id,
            )
            _record_audit(
                db, actor=actor, organization_id=organization.id,
                action="business_request.status_changed", entity_type="business_request",
                entity_id=request.id, status="SUBMITTED->REJECTED",
            )
            create_notifications(
                db,
                organization_id=organization.id,
                recipient_membership_ids=[run.requester_membership_id],
                event_type="REQUEST_REJECTED",
                title="Request rejected",
                message=f"Your request '{request.title}' was rejected at step '{step.label}'.",
                request_id=request.id,
                task_id=task.id,
            )
        else:
            next_step = db.scalar(
                select(WorkflowStep)
                .where(
                    WorkflowStep.organization_id == organization.id,
                    WorkflowStep.workflow_version_id == run.workflow_version_id,
                    WorkflowStep.sequence_number > step.sequence_number,
                )
                .order_by(WorkflowStep.sequence_number)
                .limit(1)
            )
            if next_step is not None:
                next_candidates = _eligible_candidate_ids(
                    db,
                    organization_id=organization.id,
                    requester_membership_id=run.requester_membership_id,
                    step=next_step,
                    department_id=request.department_id,
                )
                if not next_candidates:
                    raise WorkflowServiceError("No currently eligible approvers are configured for the next step.")
                next_task = ApprovalTask(
                    organization_id=organization.id,
                    workflow_run_id=run.id,
                    workflow_version_id=run.workflow_version_id,
                    step_id=next_step.id,
                    requester_membership_id=run.requester_membership_id,
                    status="PENDING",
                    created_at=now,
                )
                db.add(next_task)
                db.flush()
                db.add_all(
                    ApprovalTaskCandidate(
                        organization_id=organization.id,
                        task_id=next_task.id,
                        membership_id=candidate_id,
                        requester_membership_id=run.requester_membership_id,
                        created_at=now,
                    )
                    for candidate_id in next_candidates
                )
                run.current_step_number = next_step.sequence_number
                _append_workflow_history(
                    db, organization_id=organization.id, run_id=run.id,
                    task_id=next_task.id, event_type="TASK_CREATED",
                    actor_membership_id=membership.id,
                )
                _record_audit(
                    db, actor=actor, organization_id=organization.id,
                    action="workflow.task.created", entity_type="approval_task",
                    entity_id=next_task.id, status="PENDING", request_id=request.id,
                )
                create_notifications(
                    db,
                    organization_id=organization.id,
                    recipient_membership_ids=next_candidates,
                    event_type="APPROVAL_TASK_ASSIGNED",
                    title="Approval task assigned",
                    message=f"Approval required for '{request.title}' ({next_step.label}).",
                    request_id=request.id,
                    task_id=next_task.id,
                )
            else:
                run.state = "APPROVED"
                run.closed_at = now
                status_result = db.execute(
                    update(BusinessRequest)
                    .where(
                        BusinessRequest.organization_id == organization.id,
                        BusinessRequest.id == request.id,
                        BusinessRequest.status == "SUBMITTED",
                    )
                    .values(status="APPROVED", closed_at=now, updated_at=now)
                    .execution_options(synchronize_session=False)
                )
                if status_result.rowcount != 1:
                    raise WorkflowServiceError("Request status changed concurrently.")
                _append_request_status(
                    db, request=request, actor_membership_id=membership.id, new_status="APPROVED"
                )
                request.closed_at = now
                request.updated_at = now
                _append_workflow_history(
                    db, organization_id=organization.id, run_id=run.id, task_id=None,
                    event_type="COMPLETED", actor_membership_id=membership.id,
                )
                _record_audit(
                    db, actor=actor, organization_id=organization.id,
                    action="business_request.status_changed", entity_type="business_request",
                    entity_id=request.id, status="SUBMITTED->APPROVED",
                )
                create_notifications(
                    db,
                    organization_id=organization.id,
                    recipient_membership_ids=[run.requester_membership_id],
                    event_type="REQUEST_APPROVED",
                    title="Request approved",
                    message=f"Your request '{request.title}' has been approved.",
                    request_id=request.id,
                    task_id=task.id,
                )
        db.commit()
        db.refresh(task)
        return task
    except IntegrityError:
        db.rollback()
        raise WorkflowServiceError("Approval decision conflicted with another operation.") from None
    except Exception:
        db.rollback()
        raise


def approve_task(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    task_id: UUID,
) -> ApprovalTask:
    return _apply_task_decision(
        db, organization=organization, membership=membership, actor=actor,
        task_id=task_id, decision="APPROVED",
    )


def reject_task(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    task_id: UUID,
) -> ApprovalTask:
    return _apply_task_decision(
        db, organization=organization, membership=membership, actor=actor,
        task_id=task_id, decision="REJECTED",
    )


def list_request_workflow_history(
    db: Session,
    *,
    organization_id: UUID,
    membership_id: UUID,
    request_id: UUID,
) -> list[dict]:
    """Return the authorized request/workflow timeline with safe actor details.

    Request visibility is checked before either history table is queried. Only
    display names, status transitions, step labels, and candidate counts are
    returned; form values, audit metadata, and security details are excluded.
    """
    request = get_visible_request(
        db,
        organization_id=organization_id,
        membership_id=membership_id,
        request_id=request_id,
        action="read",
    )
    if request is None:
        raise WorkflowServiceError("Request not found.", status_code=404)

    timeline: list[tuple[datetime, int, int, str, dict]] = []

    status_rows = db.execute(
        select(RequestStatusHistory, User.display_name)
        .outerjoin(
            OrganizationMembership,
            and_(
                OrganizationMembership.organization_id == RequestStatusHistory.organization_id,
                OrganizationMembership.id == RequestStatusHistory.actor_membership_id,
            ),
        )
        .outerjoin(User, User.id == OrganizationMembership.user_id)
        .where(
            RequestStatusHistory.organization_id == organization_id,
            RequestStatusHistory.request_id == request_id,
        )
    ).all()
    for history, display_name in status_rows:
        event = {
            "event_type": history.to_status,
            "occurred_at": history.created_at,
            "actor": {"display_name": display_name} if display_name else None,
            "task_id": None,
            "step_sequence_number": None,
            "step_label": None,
            "previous_status": history.from_status,
            "new_status": history.to_status,
            "metadata": {},
        }
        timeline.append(
            (
                _utc_sort_key(history.created_at),
                0 if history.to_status == "SUBMITTED" else 2,
                history.sequence_number,
                str(history.id),
                event,
            )
        )

    candidate_count = (
        select(func.count())
        .select_from(ApprovalTaskCandidate)
        .where(
            ApprovalTaskCandidate.organization_id == WorkflowHistory.organization_id,
            ApprovalTaskCandidate.task_id == WorkflowHistory.task_id,
        )
        .scalar_subquery()
    )
    workflow_rows = db.execute(
        select(
            WorkflowHistory,
            User.display_name,
            WorkflowStep.sequence_number,
            WorkflowStep.label,
            candidate_count,
        )
        .join(
            WorkflowRun,
            and_(
                WorkflowRun.organization_id == WorkflowHistory.organization_id,
                WorkflowRun.id == WorkflowHistory.workflow_run_id,
                WorkflowRun.request_id == request_id,
            ),
        )
        .outerjoin(
            ApprovalTask,
            and_(
                ApprovalTask.organization_id == WorkflowHistory.organization_id,
                ApprovalTask.workflow_run_id == WorkflowHistory.workflow_run_id,
                ApprovalTask.id == WorkflowHistory.task_id,
            ),
        )
        .outerjoin(
            WorkflowStep,
            and_(
                WorkflowStep.organization_id == ApprovalTask.organization_id,
                WorkflowStep.workflow_version_id == ApprovalTask.workflow_version_id,
                WorkflowStep.id == ApprovalTask.step_id,
            ),
        )
        .outerjoin(
            OrganizationMembership,
            and_(
                OrganizationMembership.organization_id == WorkflowHistory.organization_id,
                OrganizationMembership.id == WorkflowHistory.actor_membership_id,
            ),
        )
        .outerjoin(User, User.id == OrganizationMembership.user_id)
        .where(WorkflowHistory.organization_id == organization_id)
    ).all()
    for history, display_name, step_number, step_label, count in workflow_rows:
        event = {
            "event_type": history.event_type,
            "occurred_at": history.created_at,
            "actor": {"display_name": display_name} if display_name else None,
            "task_id": history.task_id,
            "step_sequence_number": step_number,
            "step_label": step_label,
            "previous_status": None,
            "new_status": None,
            "metadata": (
                {"candidate_count": int(count or 0)}
                if history.event_type == "TASK_CREATED" and history.task_id is not None
                else {}
            ),
        }
        timeline.append(
            (
                _utc_sort_key(history.created_at),
                1,
                history.sequence_number,
                str(history.id),
                event,
            )
        )

    timeline.sort(key=lambda item: item[:4])
    return [item[4] for item in timeline]


def _utc_sort_key(value: datetime) -> datetime:
    """Normalize database-returned naive/aware timestamps for deterministic sorting."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def cancel_workflow_for_withdrawal(
    db: Session,
    *,
    organization_id: UUID,
    request_id: UUID,
    actor: User,
    actor_membership_id: UUID,
    event_type: str = "REQUEST_WITHDRAWN",
) -> None:
    """Cancel pending work while the caller holds the request row lock."""
    run = db.scalar(
        select(WorkflowRun)
        .where(
            WorkflowRun.organization_id == organization_id,
            WorkflowRun.request_id == request_id,
        )
        .with_for_update()
    )
    if run is None or run.state != "ACTIVE":
        return
    request_title = db.scalar(
        select(BusinessRequest.title).where(
            BusinessRequest.organization_id == organization_id,
            BusinessRequest.id == request_id,
        )
    ) or "Request"
    tasks = list(
        db.scalars(
            select(ApprovalTask)
            .where(
                ApprovalTask.organization_id == organization_id,
                ApprovalTask.workflow_run_id == run.id,
                ApprovalTask.status == "PENDING",
            )
            .order_by(ApprovalTask.created_at, ApprovalTask.id)
            .with_for_update()
        ).all()
    )
    now = utc_now()
    for task in tasks:
        result = db.execute(
            update(ApprovalTask)
            .where(
                ApprovalTask.organization_id == organization_id,
                ApprovalTask.id == task.id,
                ApprovalTask.status == "PENDING",
            )
            .values(status="CANCELLED", cancelled_at=now)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise WorkflowServiceError("Approval task changed concurrently during withdrawal.")
        _append_workflow_history(
            db, organization_id=organization_id, run_id=run.id, task_id=task.id,
            event_type="CANCELLED", actor_membership_id=actor_membership_id,
        )
        candidate_ids = list(
            db.scalars(
                select(ApprovalTaskCandidate.membership_id).where(
                    ApprovalTaskCandidate.organization_id == organization_id,
                    ApprovalTaskCandidate.task_id == task.id,
                )
            ).all()
        )
        if candidate_ids:
            action_word = "withdrawn" if event_type == "REQUEST_WITHDRAWN" else "cancelled"
            create_notifications(
                db,
                organization_id=organization_id,
                recipient_membership_ids=candidate_ids,
                event_type=event_type,
                title=f"Request {action_word}",
                message=f"Pending approval for '{request_title}' was {action_word}.",
                request_id=request_id,
                task_id=task.id,
            )
    run.state = "CANCELLED"
    run.closed_at = now
    _record_audit(
        db, actor=actor, organization_id=organization_id,
        action="workflow.run.cancelled", entity_type="workflow_run",
        entity_id=run.id, status="CANCELLED", request_id=request_id,
    )
