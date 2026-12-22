"""Organization-scoped workflow administration and approval-task APIs."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.identity.dependencies import CurrentUser
from app.modules.organizations.context import require_active_context, require_permission
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.models import BusinessRequest
from app.modules.workflows.models import (
    ApprovalTask,
    WorkflowRun,
    WorkflowStep,
    WorkflowVersion,
)
from app.modules.workflows.schemas import (
    ApprovalRequestRead,
    ApprovalTaskPage,
    ApprovalTaskRead,
    WorkflowDefinitionCreate,
    WorkflowDefinitionDetailRead,
    WorkflowDefinitionRead,
    WorkflowDefinitionUpdate,
    WorkflowHistoryEventRead,
    WorkflowStepRead,
    WorkflowStepsConfigure,
    WorkflowVersionRead,
)
from app.modules.workflows.service import (
    WorkflowServiceError,
    WorkflowStepConfig,
    approve_task,
    configure_workflow_steps,
    count_pending_approval_tasks,
    create_workflow_definition,
    create_workflow_version,
    get_pending_approval_task,
    get_workflow_definition,
    list_pending_approval_tasks,
    list_request_workflow_history,
    list_workflow_definitions,
    publish_workflow_version,
    reject_task,
    update_workflow_definition,
)

router = APIRouter(tags=["workflows and approvals"])
DatabaseSession = Annotated[Session, Depends(get_db)]
ActiveContext = Annotated[
    tuple[Organization, OrganizationMembership], Depends(require_active_context)
]
WorkflowManagerContext = Annotated[
    tuple[Organization, OrganizationMembership],
    Depends(require_permission("request_types.manage")),
]


def _raise_workflow_error(exc: WorkflowServiceError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@router.get(
    "/organization/requests/{request_id}/workflow-history",
    response_model=list[WorkflowHistoryEventRead],
)
def get_request_workflow_history(
    request_id: UUID,
    db: DatabaseSession,
    context: ActiveContext,
) -> list[WorkflowHistoryEventRead]:
    """Read the request's safe, tenant-scoped status and workflow timeline."""
    organization, membership = context
    try:
        events = list_request_workflow_history(
            db,
            organization_id=organization.id,
            membership_id=membership.id,
            request_id=request_id,
        )
    except WorkflowServiceError as exc:
        _raise_workflow_error(exc)
    return [WorkflowHistoryEventRead.model_validate(event) for event in events]


def _step_read(step: WorkflowStep) -> WorkflowStepRead:
    return WorkflowStepRead(
        id=step.id,
        sequence_number=step.sequence_number,
        label=step.label,
        approver_permission_code=step.approver_permission_code,
        approver_scope=step.approver_scope,
        department_id=step.department_id,
        rejection_behavior=step.rejection_behavior,
    )


def _version_read(
    version: WorkflowVersion, steps: list[WorkflowStep] | None = None
) -> WorkflowVersionRead:
    if steps is None:
        steps = list(version.steps)
    return WorkflowVersionRead(
        id=version.id,
        definition_id=version.workflow_definition_id,
        version_number=version.version_number,
        status=version.status,
        published_at=version.published_at,
        created_at=version.created_at,
        updated_at=version.updated_at,
        steps=[_step_read(step) for step in steps],
    )


def _approval_task_read(
    db: Session, *, task: ApprovalTask, organization_id: UUID
) -> ApprovalTaskRead:
    run = db.scalar(
        select(WorkflowRun).where(
            WorkflowRun.organization_id == organization_id,
            WorkflowRun.id == task.workflow_run_id,
        )
    )
    if run is None:
        raise HTTPException(status_code=404, detail="Approval task not found.")
    request = db.scalar(
        select(BusinessRequest).where(
            BusinessRequest.organization_id == organization_id,
            BusinessRequest.id == run.request_id,
            BusinessRequest.requester_membership_id == run.requester_membership_id,
        )
    )
    step = db.scalar(
        select(WorkflowStep).where(
            WorkflowStep.organization_id == organization_id,
            WorkflowStep.workflow_version_id == task.workflow_version_id,
            WorkflowStep.id == task.step_id,
        )
    )
    if request is None or step is None:
        raise HTTPException(status_code=404, detail="Approval task not found.")
    return ApprovalTaskRead(
        id=task.id,
        status=task.status,
        created_at=task.created_at,
        decided_at=task.decided_at,
        cancelled_at=task.cancelled_at,
        step=_step_read(step),
        request=ApprovalRequestRead(
            id=request.id,
            title=request.title,
            status=request.status,
            department_id=request.department_id,
            template_version_id=request.template_version_id,
            form_data=request.form_data,
            submitted_at=request.submitted_at,
        ),
    )


@router.post(
    "/organization/workflows",
    response_model=WorkflowDefinitionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_definition(
    payload: WorkflowDefinitionCreate,
    user: CurrentUser,
    db: DatabaseSession,
    context: WorkflowManagerContext,
) -> WorkflowDefinitionRead:
    organization, membership = context
    try:
        item = create_workflow_definition(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            request_type_id=payload.request_type_id,
            code=payload.code,
            name=payload.name,
        )
    except WorkflowServiceError as exc:
        _raise_workflow_error(exc)
    return WorkflowDefinitionRead.model_validate(item)


@router.get("/organization/workflows", response_model=list[WorkflowDefinitionRead])
def get_definitions(
    db: DatabaseSession,
    context: WorkflowManagerContext,
    request_type_id: UUID | None = None,
    include_inactive: bool = False,
) -> list[WorkflowDefinitionRead]:
    organization, _ = context
    return [
        WorkflowDefinitionRead.model_validate(item)
        for item in list_workflow_definitions(
            db,
            organization_id=organization.id,
            request_type_id=request_type_id,
            include_inactive=include_inactive,
        )
    ]


@router.get(
    "/organization/workflows/{definition_id}",
    response_model=WorkflowDefinitionDetailRead,
)
def get_definition(
    definition_id: UUID, db: DatabaseSession, context: WorkflowManagerContext
) -> WorkflowDefinitionDetailRead:
    organization, _ = context
    item = get_workflow_definition(
        db, organization_id=organization.id, definition_id=definition_id
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Workflow definition not found.")
    return WorkflowDefinitionDetailRead(
        **WorkflowDefinitionRead.model_validate(item).model_dump(),
        versions=[_version_read(version) for version in item.versions],
    )


@router.patch(
    "/organization/workflows/{definition_id}",
    response_model=WorkflowDefinitionRead,
)
def patch_definition(
    definition_id: UUID,
    payload: WorkflowDefinitionUpdate,
    user: CurrentUser,
    db: DatabaseSession,
    context: WorkflowManagerContext,
) -> WorkflowDefinitionRead:
    organization, membership = context
    try:
        item = update_workflow_definition(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            definition_id=definition_id,
            name=payload.name,
            is_active=payload.is_active,
        )
    except WorkflowServiceError as exc:
        _raise_workflow_error(exc)
    return WorkflowDefinitionRead.model_validate(item)


@router.post(
    "/organization/workflows/{definition_id}/versions",
    response_model=WorkflowVersionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_version(
    definition_id: UUID,
    user: CurrentUser,
    db: DatabaseSession,
    context: WorkflowManagerContext,
) -> WorkflowVersionRead:
    organization, membership = context
    try:
        item = create_workflow_version(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            definition_id=definition_id,
        )
    except WorkflowServiceError as exc:
        _raise_workflow_error(exc)
    return _version_read(item, [])


@router.put(
    "/organization/workflow-versions/{version_id}/steps",
    response_model=WorkflowVersionRead,
)
def configure_steps(
    version_id: UUID,
    payload: WorkflowStepsConfigure,
    user: CurrentUser,
    db: DatabaseSession,
    context: WorkflowManagerContext,
) -> WorkflowVersionRead:
    organization, membership = context
    try:
        steps = configure_workflow_steps(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            version_id=version_id,
            steps=[
                WorkflowStepConfig(
                    sequence_number=step.sequence_number,
                    label=step.label,
                    approver_permission_code=step.approver_permission_code,
                    approver_scope=step.approver_scope,
                    department_id=step.department_id,
                    rejection_behavior=step.rejection_behavior,
                )
                for step in payload.steps
            ],
        )
        version = db.scalar(
            select(WorkflowVersion).where(
                WorkflowVersion.organization_id == organization.id,
                WorkflowVersion.id == version_id,
            )
        )
    except WorkflowServiceError as exc:
        _raise_workflow_error(exc)
    if version is None:
        raise HTTPException(status_code=404, detail="Workflow version not found.")
    return _version_read(version, steps)


@router.post(
    "/organization/workflow-versions/{version_id}/publish",
    response_model=WorkflowVersionRead,
)
def publish_version(
    version_id: UUID,
    user: CurrentUser,
    db: DatabaseSession,
    context: WorkflowManagerContext,
) -> WorkflowVersionRead:
    organization, membership = context
    try:
        version = publish_workflow_version(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            version_id=version_id,
        )
    except WorkflowServiceError as exc:
        _raise_workflow_error(exc)
    steps = list(
        db.scalars(
            select(WorkflowStep)
            .where(
                WorkflowStep.organization_id == organization.id,
                WorkflowStep.workflow_version_id == version.id,
            )
            .order_by(WorkflowStep.sequence_number)
        ).all()
    )
    return _version_read(version, steps)


@router.get("/organization/approval-tasks", response_model=ApprovalTaskPage)
def get_pending_tasks(
    db: DatabaseSession,
    user: CurrentUser,
    context: ActiveContext,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ApprovalTaskPage:
    organization, membership = context
    try:
        tasks = list_pending_approval_tasks(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        total = count_pending_approval_tasks(
            db, organization=organization, membership=membership, actor=user
        )
    except WorkflowServiceError as exc:
        _raise_workflow_error(exc)
    return ApprovalTaskPage(
        items=[_approval_task_read(db, task=task, organization_id=organization.id) for task in tasks],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/organization/approval-tasks/{task_id}", response_model=ApprovalTaskRead
)
def get_pending_task(
    task_id: UUID,
    db: DatabaseSession,
    user: CurrentUser,
    context: ActiveContext,
) -> ApprovalTaskRead:
    organization, membership = context
    try:
        task = get_pending_approval_task(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            task_id=task_id,
        )
    except WorkflowServiceError as exc:
        _raise_workflow_error(exc)
    return _approval_task_read(db, task=task, organization_id=organization.id)


@router.post(
    "/organization/approval-tasks/{task_id}/approve", response_model=ApprovalTaskRead
)
def approve_pending_task(
    task_id: UUID,
    db: DatabaseSession,
    user: CurrentUser,
    context: ActiveContext,
) -> ApprovalTaskRead:
    organization, membership = context
    try:
        task = approve_task(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            task_id=task_id,
        )
    except WorkflowServiceError as exc:
        _raise_workflow_error(exc)
    return _approval_task_read(db, task=task, organization_id=organization.id)


@router.post(
    "/organization/approval-tasks/{task_id}/reject", response_model=ApprovalTaskRead
)
def reject_pending_task(
    task_id: UUID,
    db: DatabaseSession,
    user: CurrentUser,
    context: ActiveContext,
) -> ApprovalTaskRead:
    organization, membership = context
    try:
        task = reject_task(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            task_id=task_id,
        )
    except WorkflowServiceError as exc:
        _raise_workflow_error(exc)
    return _approval_task_read(db, task=task, organization_id=organization.id)
