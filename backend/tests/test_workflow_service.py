"""Focused SQLite service tests for Phase 6 workflow configuration."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, configure_mappers

from app.modules.requests import lifecycle as request_lifecycle
from app.database.base import Base
from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.identity.models import User
from app.modules.organizations.models import (
    Department, DepartmentMembership, Organization, OrganizationMembership,
)
from app.modules.requests.lifecycle import (
    RequestLifecycleError, cancel_request, create_request_draft, submit_request, withdraw_request,
)
from app.modules.requests.models import (
    BusinessRequest, RequestStatusHistory, RequestTemplate, RequestTemplateVersion, RequestType,
)
from app.modules.requests.schemas import BusinessRequestCreate
from app.modules.workflows.models import (
    ApprovalDecision, ApprovalTask, ApprovalTaskCandidate, ImmutablePublishedWorkflowError,
    WorkflowDefinition, WorkflowHistory, WorkflowRun, WorkflowStep, WorkflowVersion,
)
from app.modules.workflows.service import (
    WorkflowServiceError, WorkflowStepConfig, approve_task, configure_workflow_steps,
    create_workflow_definition, create_workflow_version,
    get_pending_approval_task, initialize_workflow_for_submission,
    list_pending_approval_tasks, publish_workflow_version, reject_task,
    _eligible_candidate_ids,
    resolve_published_workflow,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite+pysqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    configure_mappers()
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def _context(db: Session, *, approval_required: bool = True):
    org = Organization(name="Workflow Co", slug=f"workflow-{uuid4().hex[:10]}", status="active", is_active=True)
    manager_user = User(email=f"manager-{uuid4().hex}@workflowx-test.com", password_hash="test-hash", display_name="Workflow Manager")
    requester_user = User(email=f"requester-{uuid4().hex}@workflowx-test.com", password_hash="test-hash", display_name="Requester")
    approver_user = User(email=f"approver-{uuid4().hex}@workflowx-test.com", password_hash="test-hash", display_name="Approver")
    finance_user = User(email=f"finance-{uuid4().hex}@workflowx-test.com", password_hash="test-hash", display_name="Finance Approver")
    db.add_all([org, manager_user, requester_user, approver_user, finance_user])
    db.flush()
    manager = OrganizationMembership(organization_id=org.id, user_id=manager_user.id, status="active")
    requester = OrganizationMembership(organization_id=org.id, user_id=requester_user.id, status="active")
    approver = OrganizationMembership(organization_id=org.id, user_id=approver_user.id, status="active")
    finance = OrganizationMembership(organization_id=org.id, user_id=finance_user.id, status="active")
    request_type = RequestType(organization_id=org.id, code="purchase", name="Purchase", approval_required=approval_required)
    manage_permission = Permission(code="request_types.manage", description="Manage request types and workflows")
    department_permission = Permission(code="approvals.approve.department", description="Department approvals")
    finance_permission = Permission(code="approvals.approve.finance", description="Finance approvals")
    db.add_all([manager, requester, approver, finance, request_type, manage_permission, department_permission, finance_permission])
    db.flush()
    manager_role = Role(organization_id=org.id, name="Workflow Manager", is_active=True)
    approver_role = Role(organization_id=org.id, name="Department Approver", is_active=True)
    finance_role = Role(organization_id=org.id, name="Finance Approver", is_active=True)
    db.add_all([manager_role, approver_role, finance_role])
    db.flush()
    manager_role.permissions.append(manage_permission)
    approver_role.permissions.append(department_permission)
    finance_role.permissions.append(finance_permission)
    db.add_all([
        MembershipRole(organization_id=org.id, membership_id=manager.id, role_id=manager_role.id),
        MembershipRole(organization_id=org.id, membership_id=approver.id, role_id=approver_role.id),
        MembershipRole(organization_id=org.id, membership_id=finance.id, role_id=finance_role.id),
        # Exercise the explicit requester exclusion in candidate resolution.
        MembershipRole(organization_id=org.id, membership_id=requester.id, role_id=approver_role.id),
    ])
    department = Department(organization_id=org.id, name="Operations", is_active=True)
    db.add(department)
    db.flush()
    db.add_all([
        DepartmentMembership(organization_id=org.id, membership_id=requester.id, department_id=department.id),
        DepartmentMembership(organization_id=org.id, membership_id=approver.id, department_id=department.id),
    ])
    template = RequestTemplate(organization_id=org.id, request_type_id=request_type.id, slug="purchase", name="Purchase request", is_active=True)
    db.add(template)
    db.flush()
    template_version = RequestTemplateVersion(
        organization_id=org.id, template_id=template.id, version_number=1,
        form_definition={
            "fields": [
                {
                    "id": "purpose",
                    "label": "Purpose",
                    "type": "text",
                    "required": True,
                }
            ]
        }, status="PUBLISHED",
        published_at=datetime.now(UTC), created_by_membership_id=manager.id,
    )
    db.add(template_version)
    db.flush()
    db.commit()
    return {
        "org": org, "manager_user": manager_user, "manager": manager,
        "requester_user": requester_user, "requester": requester,
        "approver": approver, "approver_user": approver_user,
        "finance": finance, "finance_user": finance_user,
        "request_type": request_type,
        "department": department, "template_version": template_version,
    }


def _create_published_workflow(db: Session, context, *, steps=None):
    definition = create_workflow_definition(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], request_type_id=context["request_type"].id,
        code="purchase-approval", name="Purchase approval",
    )
    version = create_workflow_version(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], definition_id=definition.id,
    )
    configure_workflow_steps(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], version_id=version.id,
        steps=steps or [WorkflowStepConfig(
            sequence_number=1, label="Department review",
            approver_permission_code="approvals.approve.department",
            approver_scope="REQUEST_DEPARTMENT",
        )],
    )
    version = publish_workflow_version(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], version_id=version.id,
    )
    return definition, version


def _draft(db: Session, context, *, department_id=None):
    request, created = create_request_draft(
        db, organization=context["org"], membership=context["requester"],
        actor=context["requester_user"],
        payload=BusinessRequestCreate(
            template_version_id=context["template_version"].id,
            title="Laptop", department_id=department_id,
            form_data={"purpose": "Workflow service test"},
        ),
    )
    assert created
    return request


def test_workflow_management_permission_and_definition_version_services(db):
    context = _context(db)
    definition, published = _create_published_workflow(db, context)
    assert definition.organization_id == context["org"].id
    assert published.version_number == 1
    assert published.status == "PUBLISHED"
    assert published.published_at is not None
    with pytest.raises(WorkflowServiceError, match="request_types.manage"):
        create_workflow_version(
            db, organization=context["org"], membership=context["requester"],
            actor=context["requester_user"], definition_id=definition.id,
        )


def test_inactive_organization_membership_cannot_manage_workflows(db):
    context = _context(db)
    context["manager"].status = "inactive"
    db.commit()

    with pytest.raises(WorkflowServiceError, match="Active organization membership"):
        create_workflow_definition(
            db, organization=context["org"], membership=context["manager"],
            actor=context["manager_user"], request_type_id=context["request_type"].id,
            code="inactive-manager", name="Inactive manager",
        )


def test_request_draft_rejects_department_from_another_organization(db):
    context = _context(db)
    other = Organization(
        name="Other", slug=f"other-{uuid4().hex[:10]}", status="active", is_active=True
    )
    db.add(other)
    db.flush()
    foreign_department = Department(
        organization_id=other.id, name="Foreign department", is_active=True
    )
    db.add(foreign_department)
    db.commit()

    with pytest.raises(RequestLifecycleError, match="not an active assignment"):
        create_request_draft(
            db, organization=context["org"], membership=context["requester"],
            actor=context["requester_user"],
            payload=BusinessRequestCreate(
                template_version_id=context["template_version"].id,
                title="Cross tenant department", department_id=foreign_department.id,
                form_data={"purpose": "Validate department ownership"},
            ),
        )


def test_step_configuration_and_published_version_immutability(db):
    context = _context(db)
    definition = create_workflow_definition(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], request_type_id=context["request_type"].id,
        code="purchase", name="Purchase",
    )
    version = create_workflow_version(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], definition_id=definition.id,
    )
    steps = [
        WorkflowStepConfig(1, "Department", "approvals.approve.department", "REQUEST_DEPARTMENT"),
        WorkflowStepConfig(2, "Finance", "approvals.approve.finance", "ORGANIZATION"),
    ]
    configured = configure_workflow_steps(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], version_id=version.id, steps=steps,
    )
    assert [step.sequence_number for step in configured] == [1, 2]
    published = publish_workflow_version(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], version_id=version.id,
    )
    with pytest.raises(WorkflowServiceError, match="cannot be modified"):
        configure_workflow_steps(
            db, organization=context["org"], membership=context["manager"],
            actor=context["manager_user"], version_id=published.id, steps=steps,
        )
    db.expire_all()
    persisted = db.get(WorkflowVersion, published.id)
    persisted.version_number += 1
    with pytest.raises(ImmutablePublishedWorkflowError):
        db.flush()
    db.rollback()


def test_workflow_management_and_resolution_are_tenant_scoped(db):
    context = _context(db)
    other = Organization(name="Other", slug=f"other-{uuid4().hex[:10]}", status="active", is_active=True)
    db.add(other)
    db.flush()
    other_type = RequestType(organization_id=other.id, code="other", name="Other")
    db.add(other_type)
    db.commit()
    with pytest.raises(WorkflowServiceError, match="Active request type not found"):
        create_workflow_definition(
            db, organization=context["org"], membership=context["manager"],
            actor=context["manager_user"], request_type_id=other_type.id,
            code="cross", name="Cross tenant",
        )
    with pytest.raises(WorkflowServiceError, match="Request type not found"):
        resolve_published_workflow(
            db, organization_id=context["org"].id, request_type_id=other_type.id
        )


def test_resolution_respects_approval_required_and_published_workflow(db):
    context = _context(db, approval_required=False)
    assert resolve_published_workflow(
        db, organization_id=context["org"].id,
        request_type_id=context["request_type"].id,
    ) is None
    context["request_type"].approval_required = True
    db.commit()
    with pytest.raises(WorkflowServiceError, match="no active workflow"):
        resolve_published_workflow(
            db, organization_id=context["org"].id,
            request_type_id=context["request_type"].id,
        )
    _definition, version = _create_published_workflow(db, context)
    assert resolve_published_workflow(
        db, organization_id=context["org"].id,
        request_type_id=context["request_type"].id,
    ).id == version.id


def test_submission_creates_run_first_task_candidates_and_history_atomically(db):
    context = _context(db)
    _create_published_workflow(db, context)
    request = _draft(db, context)
    assert request.department_id == context["department"].id
    submitted = submit_request(
        db, organization=context["org"], membership=context["requester"],
        actor=context["requester_user"], request_id=request.id,
    )
    assert submitted.status == "SUBMITTED"
    run = db.scalar(select(WorkflowRun).where(WorkflowRun.request_id == request.id))
    task = db.scalar(select(ApprovalTask).where(ApprovalTask.workflow_run_id == run.id))
    candidates = list(db.scalars(
        select(ApprovalTaskCandidate).where(ApprovalTaskCandidate.task_id == task.id)
    ).all())
    history = list(db.scalars(
        select(WorkflowHistory).where(WorkflowHistory.workflow_run_id == run.id)
        .order_by(WorkflowHistory.sequence_number)
    ).all())
    assert run.state == "ACTIVE"
    assert task.status == "PENDING"
    assert [candidate.membership_id for candidate in candidates] == [context["approver"].id]
    assert context["requester"].id not in {item.membership_id for item in candidates}
    assert [item.event_type for item in history] == ["RUN_CREATED", "TASK_CREATED"]
    assert [item.sequence_number for item in history] == [1, 2]


def test_inactive_department_members_are_not_approval_candidates(db):
    context = _context(db)
    _create_published_workflow(db, context)
    version = db.scalar(select(WorkflowVersion).where(
        WorkflowVersion.organization_id == context["org"].id,
    ))
    approval_step = db.scalar(select(WorkflowStep).where(
        WorkflowStep.organization_id == context["org"].id,
        WorkflowStep.workflow_version_id == version.id,
    ))
    context["department"].is_active = False
    db.commit()

    assert _eligible_candidate_ids(
        db, organization_id=context["org"].id,
        requester_membership_id=context["requester"].id,
        step=approval_step, department_id=context["department"].id,
    ) == []


def test_multiple_departments_require_explicit_selection_for_department_workflow(db):
    context = _context(db)
    second = Department(organization_id=context["org"].id, name="Finance", is_active=True)
    db.add(second)
    db.flush()
    db.add(DepartmentMembership(
        organization_id=context["org"].id,
        membership_id=context["requester"].id,
        department_id=second.id,
    ))
    db.add(DepartmentMembership(
        organization_id=context["org"].id,
        membership_id=context["approver"].id,
        department_id=second.id,
    ))
    db.commit()
    _create_published_workflow(db, context)
    request = _draft(db, context)
    with pytest.raises(RequestLifecycleError, match="Select one"):
        submit_request(
            db, organization=context["org"], membership=context["requester"],
            actor=context["requester_user"], request_id=request.id,
        )
    assert db.get(BusinessRequest, request.id).status == "DRAFT"
    request = _draft(db, context, department_id=second.id)
    submitted = submit_request(
        db, organization=context["org"], membership=context["requester"],
        actor=context["requester_user"], request_id=request.id,
    )
    assert submitted.department_id == second.id
    assert db.scalar(select(WorkflowRun.id).where(WorkflowRun.request_id == request.id)) is not None


def test_missing_department_rolls_back_workflow_initialization(db):
    context = _context(db)
    _create_published_workflow(db, context)
    db.execute(DepartmentMembership.__table__.delete().where(
        DepartmentMembership.organization_id == context["org"].id,
        DepartmentMembership.membership_id == context["requester"].id,
    ))
    db.commit()
    request = _draft(db, context)
    with pytest.raises(RequestLifecycleError, match="active department assignment"):
        submit_request(
            db, organization=context["org"], membership=context["requester"],
            actor=context["requester_user"], request_id=request.id,
        )
    assert db.get(BusinessRequest, request.id).status == "DRAFT"
    assert db.scalar(select(WorkflowRun.id).where(WorkflowRun.request_id == request.id)) is None


def test_unexpected_initialization_error_after_flush_rolls_back_everything(db, monkeypatch):
    context = _context(db)
    _create_published_workflow(db, context)
    request = _draft(db, context)
    original_initialize = request_lifecycle.initialize_workflow_for_submission

    def fail_after_flush(*args, **kwargs):
        initialized = original_initialize(*args, **kwargs)
        assert initialized.run is not None
        db.flush()
        assert db.scalar(select(WorkflowRun.id).where(
            WorkflowRun.request_id == request.id
        )) is not None
        raise RuntimeError("injected post-flush failure")

    monkeypatch.setattr(
        request_lifecycle, "initialize_workflow_for_submission", fail_after_flush
    )
    with pytest.raises(RuntimeError, match="injected post-flush failure"):
        submit_request(
            db, organization=context["org"], membership=context["requester"],
            actor=context["requester_user"], request_id=request.id,
        )

    assert db.get(BusinessRequest, request.id).status == "DRAFT"
    assert db.scalar(select(WorkflowRun.id).where(WorkflowRun.request_id == request.id)) is None
    assert db.scalar(select(ApprovalTask.id).where(
        ApprovalTask.workflow_run_id.is_not(None)
    )) is None
    assert db.scalar(
        select(func.count()).select_from(ApprovalTaskCandidate)
    ) == 0
    assert db.scalar(select(WorkflowHistory.id)) is None


def test_approval_not_required_submits_without_workflow_run(db):
    context = _context(db, approval_required=False)
    request = _draft(db, context)
    submitted = submit_request(
        db, organization=context["org"], membership=context["requester"],
        actor=context["requester_user"], request_id=request.id,
    )
    assert submitted.status == "SUBMITTED"
    assert db.scalar(select(WorkflowRun.id).where(WorkflowRun.request_id == request.id)) is None


def test_duplicate_workflow_run_initialization_is_rejected(db):
    context = _context(db)
    _create_published_workflow(db, context)
    request = _draft(db, context)
    submit_request(
        db, organization=context["org"], membership=context["requester"],
        actor=context["requester_user"], request_id=request.id,
    )
    with pytest.raises(WorkflowServiceError, match="already exists"):
        initialize_workflow_for_submission(
            db, organization_id=context["org"].id, request_id=request.id,
            requester_membership_id=context["requester"].id,
            actor=context["requester_user"],
        )


def _two_step_workflow(db, context):
    return _create_published_workflow(
        db, context,
        steps=[
            WorkflowStepConfig(
                1, "Department review", "approvals.approve.department", "REQUEST_DEPARTMENT"
            ),
            WorkflowStepConfig(
                2, "Finance review", "approvals.approve.finance", "ORGANIZATION"
            ),
        ],
    )


def _submit_for_approval(db, context, *, two_steps=False):
    if two_steps:
        _two_step_workflow(db, context)
    else:
        _create_published_workflow(db, context)
    request = _draft(db, context)
    submit_request(
        db, organization=context["org"], membership=context["requester"],
        actor=context["requester_user"], request_id=request.id,
    )
    task = db.scalar(
        select(ApprovalTask)
        .join(
            WorkflowRun,
            (WorkflowRun.organization_id == ApprovalTask.organization_id)
            & (WorkflowRun.id == ApprovalTask.workflow_run_id),
        )
        .where(WorkflowRun.request_id == request.id)
        .order_by(ApprovalTask.created_at, ApprovalTask.id)
    )
    return request, task


def test_pending_task_list_and_detail_require_current_eligible_candidate(db):
    context = _context(db)
    request, task = _submit_for_approval(db, context)
    assert [item.id for item in list_pending_approval_tasks(
        db, organization=context["org"], membership=context["approver"],
        actor=context["approver_user"],
    )] == [task.id]
    assert get_pending_approval_task(
        db, organization=context["org"], membership=context["approver"],
        actor=context["approver_user"], task_id=task.id,
    ).id == task.id
    assert list_pending_approval_tasks(
        db, organization=context["org"], membership=context["requester"],
        actor=context["requester_user"],
    ) == []
    assert list_pending_approval_tasks(
        db, organization=context["org"], membership=context["finance"],
        actor=context["finance_user"],
    ) == []
    assert db.get(BusinessRequest, request.id).status == "SUBMITTED"
    with pytest.raises(WorkflowServiceError, match="not found"):
        get_pending_approval_task(
            db, organization=context["org"], membership=context["requester"],
            actor=context["requester_user"], task_id=task.id,
        )
    with pytest.raises(WorkflowServiceError, match="not currently eligible"):
        approve_task(
            db, organization=context["org"], membership=context["finance"],
            actor=context["finance_user"], task_id=task.id,
        )


def test_approval_advances_sequentially_and_final_approval_completes_request(db):
    context = _context(db)
    request, first_task = _submit_for_approval(db, context, two_steps=True)

    decided_first = approve_task(
        db, organization=context["org"], membership=context["approver"],
        actor=context["approver_user"], task_id=first_task.id,
    )
    run = db.scalar(select(WorkflowRun).where(WorkflowRun.request_id == request.id))
    tasks = list(db.scalars(
        select(ApprovalTask).where(ApprovalTask.workflow_run_id == run.id)
        .order_by(ApprovalTask.created_at, ApprovalTask.id)
    ).all())
    assert decided_first.status == "APPROVED"
    assert run.current_step_number == 2
    assert len(tasks) == 2
    second_task = next(item for item in tasks if item.id != first_task.id)
    assert second_task.status == "PENDING"
    assert [item.id for item in list_pending_approval_tasks(
        db, organization=context["org"], membership=context["finance"],
        actor=context["finance_user"],
    )] == [second_task.id]

    approve_task(
        db, organization=context["org"], membership=context["finance"],
        actor=context["finance_user"], task_id=second_task.id,
    )
    db.refresh(run)
    db.refresh(request)
    assert run.state == "APPROVED"
    assert run.closed_at is not None
    assert request.status == "APPROVED"
    assert request.closed_at is not None
    assert [row.decision for row in db.scalars(
        select(ApprovalDecision).where(ApprovalDecision.organization_id == context["org"].id)
        .order_by(ApprovalDecision.decided_at)
    ).all()] == ["APPROVED", "APPROVED"]
    assert [row.to_status for row in db.scalars(
        select(RequestStatusHistory).where(RequestStatusHistory.request_id == request.id)
        .order_by(RequestStatusHistory.sequence_number)
    ).all()] == ["SUBMITTED", "APPROVED"]
    assert [row.event_type for row in db.scalars(
        select(WorkflowHistory).where(WorkflowHistory.workflow_run_id == run.id)
        .order_by(WorkflowHistory.sequence_number)
    ).all()] == [
        "RUN_CREATED", "TASK_CREATED", "APPROVED", "TASK_CREATED",
        "APPROVED", "COMPLETED",
    ]


def test_rejection_terminates_workflow_and_request(db):
    context = _context(db)
    request, task = _submit_for_approval(db, context, two_steps=True)
    rejected = reject_task(
        db, organization=context["org"], membership=context["approver"],
        actor=context["approver_user"], task_id=task.id,
    )
    run = db.scalar(select(WorkflowRun).where(WorkflowRun.request_id == request.id))
    db.refresh(request)
    assert rejected.status == "REJECTED"
    assert run.state == "REJECTED"
    assert request.status == "REJECTED"
    assert db.scalar(select(ApprovalDecision.id).where(
        ApprovalDecision.task_id == task.id,
        ApprovalDecision.decision == "REJECTED",
    )) is not None
    assert db.scalar(select(ApprovalTask.id).where(
        ApprovalTask.workflow_run_id == run.id,
        ApprovalTask.status == "PENDING",
    )) is None
    events = list(db.scalars(
        select(WorkflowHistory).where(WorkflowHistory.workflow_run_id == run.id)
        .order_by(WorkflowHistory.sequence_number)
    ).all())
    assert [item.event_type for item in events[-2:]] == ["REJECTED", "REJECTED"]
    assert events[-2].task_id == task.id
    assert events[-1].task_id is None
    assert "COMPLETED" not in [item.event_type for item in events]


def test_revoked_permission_or_inactive_membership_cannot_decide(db):
    context = _context(db)
    request, task = _submit_for_approval(db, context)
    role = db.scalar(select(Role).where(
        Role.organization_id == context["org"].id,
        Role.name == "Department Approver",
    ))
    role.permissions.clear()
    db.commit()
    with pytest.raises(WorkflowServiceError, match="not currently eligible"):
        approve_task(
            db, organization=context["org"], membership=context["approver"],
            actor=context["approver_user"], task_id=task.id,
        )
    assert db.scalar(select(ApprovalDecision.id)) is None
    assert db.get(BusinessRequest, request.id).status == "SUBMITTED"
    assert db.scalar(select(ApprovalTask.status).where(ApprovalTask.id == task.id)) == "PENDING"

    role.permissions.append(db.scalar(select(Permission).where(
        Permission.code == "approvals.approve.department"
    )))
    context["approver"].status = "inactive"
    db.commit()
    with pytest.raises(WorkflowServiceError, match="Active organization membership"):
        approve_task(
            db, organization=context["org"], membership=context["approver"],
            actor=context["approver_user"], task_id=task.id,
        )
    assert db.scalar(select(ApprovalDecision.id)) is None
    assert db.scalar(select(ApprovalTask.status).where(ApprovalTask.id == task.id)) == "PENDING"


@pytest.mark.parametrize("inactive_target", ["role", "department"])
def test_inactive_role_or_department_cannot_approve(db, inactive_target):
    context = _context(db)
    request, task = _submit_for_approval(db, context)
    if inactive_target == "role":
        role = db.scalar(select(Role).where(
            Role.organization_id == context["org"].id,
            Role.name == "Department Approver",
        ))
        role.is_active = False
    else:
        context["department"].is_active = False
    db.commit()

    with pytest.raises(WorkflowServiceError, match="not currently eligible"):
        approve_task(
            db, organization=context["org"], membership=context["approver"],
            actor=context["approver_user"], task_id=task.id,
        )
    assert db.get(BusinessRequest, request.id).status == "SUBMITTED"
    assert db.scalar(select(ApprovalDecision.id).where(ApprovalDecision.task_id == task.id)) is None
    assert db.scalar(select(ApprovalTask.status).where(ApprovalTask.id == task.id)) == "PENDING"


def test_admin_cancel_request_cancels_active_workflow_and_pending_tasks(db):
    context = _context(db)
    cancel_perm = Permission(code="requests.cancel", description="Cancel requests")
    read_all_perm = Permission(code="requests.read.all", description="Read all requests")
    cancel_role = Role(organization_id=context["org"].id, name="Request Canceller", is_active=True)
    cancel_role.permissions.extend([cancel_perm, read_all_perm])
    db.add_all([cancel_perm, read_all_perm, cancel_role])
    db.flush()
    db.add(MembershipRole(
        organization_id=context["org"].id,
        membership_id=context["manager"].id,
        role_id=cancel_role.id,
    ))
    db.commit()

    request, first_task = _submit_for_approval(db, context, two_steps=True)
    run = db.scalar(select(WorkflowRun).where(WorkflowRun.request_id == request.id))
    cancel_request(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], request_id=request.id,
    )
    db.refresh(request)
    db.refresh(run)
    db.refresh(first_task)
    assert request.status == "CANCELLED"
    assert request.closed_at is not None
    assert run.state == "CANCELLED"
    assert run.closed_at is not None
    assert first_task.status == "CANCELLED"
    assert first_task.cancelled_at is not None
    assert db.scalar(select(WorkflowHistory.id).where(
        WorkflowHistory.workflow_run_id == run.id,
        WorkflowHistory.event_type == "CANCELLED",
    )) is not None


def test_configure_workflow_steps_rejects_return_to_requester_and_accepts_reject_request(db):
    context = _context(db)
    definition = create_workflow_definition(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], request_type_id=context["request_type"].id,
        code="reject-check", name="Reject Check",
    )
    version = create_workflow_version(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], definition_id=definition.id,
    )
    with pytest.raises(WorkflowServiceError, match="RETURN_TO_REQUESTER") as exc_info:
        configure_workflow_steps(
            db, organization=context["org"], membership=context["manager"],
            actor=context["manager_user"], version_id=version.id,
            steps=[WorkflowStepConfig(
                sequence_number=1, label="Dept Review",
                approver_permission_code="approvals.approve.department",
                approver_scope="REQUEST_DEPARTMENT",
                rejection_behavior="RETURN_TO_REQUESTER",
            )],
        )
    assert exc_info.value.status_code == 422

    steps = configure_workflow_steps(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], version_id=version.id,
        steps=[WorkflowStepConfig(
            sequence_number=1, label="Dept Review",
            approver_permission_code="approvals.approve.department",
            approver_scope="REQUEST_DEPARTMENT",
        )],
    )
    assert [step.rejection_behavior for step in steps] == ["REJECT_REQUEST"]


def test_duplicate_decision_is_rejected_and_requester_cannot_decide(db):
    context = _context(db)
    request, task = _submit_for_approval(db, context)
    with pytest.raises(WorkflowServiceError, match="Requesters cannot approve"):
        approve_task(
            db, organization=context["org"], membership=context["requester"],
            actor=context["requester_user"], task_id=task.id,
        )
    approve_task(
        db, organization=context["org"], membership=context["approver"],
        actor=context["approver_user"], task_id=task.id,
    )
    with pytest.raises(WorkflowServiceError, match="no longer pending"):
        approve_task(
            db, organization=context["org"], membership=context["approver"],
            actor=context["approver_user"], task_id=task.id,
        )
    assert db.scalar(select(func.count()).select_from(ApprovalDecision).where(
        ApprovalDecision.task_id == task.id
    )) == 1
    assert db.get(BusinessRequest, request.id).status == "APPROVED"


def test_foreign_organization_cannot_list_or_retrieve_approval_task(db):
    context = _context(db)
    _request, task = _submit_for_approval(db, context)
    other_org = Organization(
        name="Other", slug=f"other-{uuid4().hex[:10]}", status="active", is_active=True
    )
    other_user = User(
        email=f"other-{uuid4().hex}@workflowx-test.com", password_hash="test-hash",
        display_name="Other member",
    )
    db.add_all([other_org, other_user])
    db.flush()
    other_member = OrganizationMembership(
        organization_id=other_org.id, user_id=other_user.id, status="active"
    )
    db.add(other_member)
    db.commit()

    assert list_pending_approval_tasks(
        db, organization=other_org, membership=other_member, actor=other_user,
    ) == []
    with pytest.raises(WorkflowServiceError, match="not found"):
        get_pending_approval_task(
            db, organization=other_org, membership=other_member, actor=other_user,
            task_id=task.id,
        )


def test_withdrawal_cancels_pending_tasks_and_preserves_decisions(db):
    context = _context(db)
    request, first_task = _submit_for_approval(db, context, two_steps=True)
    approve_task(
        db, organization=context["org"], membership=context["approver"],
        actor=context["approver_user"], task_id=first_task.id,
    )
    run = db.scalar(select(WorkflowRun).where(WorkflowRun.request_id == request.id))
    withdraw_request(
        db, organization=context["org"], membership=context["requester"],
        actor=context["requester_user"], request_id=request.id,
    )
    db.refresh(request)
    db.refresh(run)
    task_states = list(db.scalars(
        select(ApprovalTask.status).where(ApprovalTask.workflow_run_id == run.id)
    ).all())
    assert request.status == "WITHDRAWN"
    assert run.state == "CANCELLED"
    assert sorted(task_states) == ["APPROVED", "CANCELLED"]
    assert db.scalar(select(func.count()).select_from(ApprovalDecision).where(
        ApprovalDecision.task_id == first_task.id,
        ApprovalDecision.decision == "APPROVED",
    )) == 1
    assert db.scalar(select(WorkflowHistory.id).where(
        WorkflowHistory.workflow_run_id == run.id,
        WorkflowHistory.event_type == "CANCELLED",
    )) is not None


def test_decision_failure_rolls_back_task_decision_and_status(db, monkeypatch):
    context = _context(db)
    request, task = _submit_for_approval(db, context)

    def fail_audit(*args, **kwargs):
        raise RuntimeError("injected audit failure")

    monkeypatch.setattr("app.modules.workflows.service._record_audit", fail_audit)
    with pytest.raises(RuntimeError, match="injected audit failure"):
        approve_task(
            db, organization=context["org"], membership=context["approver"],
            actor=context["approver_user"], task_id=task.id,
        )
    assert db.get(BusinessRequest, request.id).status == "SUBMITTED"
    assert db.scalar(select(ApprovalDecision.id).where(ApprovalDecision.task_id == task.id)) is None
    assert db.scalar(select(ApprovalTask.status).where(ApprovalTask.id == task.id)) == "PENDING"


def test_admin_cancel_request_cancels_active_workflow_and_pending_tasks(db):
    context = _context(db)
    cancel_perm = Permission(code="requests.cancel", description="Cancel requests")
    read_all_perm = Permission(code="requests.read.all", description="Read all requests")
    cancel_role = Role(organization_id=context["org"].id, name="Request Canceller", is_active=True)
    cancel_role.permissions.extend([cancel_perm, read_all_perm])
    db.add_all([cancel_perm, read_all_perm, cancel_role])
    db.flush()
    db.add(MembershipRole(
        organization_id=context["org"].id,
        membership_id=context["manager"].id,
        role_id=cancel_role.id,
    ))
    db.commit()

    request, first_task = _submit_for_approval(db, context, two_steps=True)
    run = db.scalar(select(WorkflowRun).where(WorkflowRun.request_id == request.id))
    cancel_request(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], request_id=request.id,
    )
    db.refresh(request)
    db.refresh(run)
    db.refresh(first_task)
    assert request.status == "CANCELLED"
    assert request.closed_at is not None
    assert run.state == "CANCELLED"
    assert run.closed_at is not None
    assert first_task.status == "CANCELLED"
    assert first_task.cancelled_at is not None
    assert db.scalar(select(WorkflowHistory.id).where(
        WorkflowHistory.workflow_run_id == run.id,
        WorkflowHistory.event_type == "CANCELLED",
    )) is not None


def test_configure_workflow_steps_rejects_return_to_requester_and_accepts_reject_request(db):
    context = _context(db)
    definition = create_workflow_definition(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], request_type_id=context["request_type"].id,
        code="reject-check", name="Reject Check",
    )
    version = create_workflow_version(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], definition_id=definition.id,
    )
    with pytest.raises(WorkflowServiceError, match="RETURN_TO_REQUESTER") as exc_info:
        configure_workflow_steps(
            db, organization=context["org"], membership=context["manager"],
            actor=context["manager_user"], version_id=version.id,
            steps=[WorkflowStepConfig(
                sequence_number=1, label="Dept Review",
                approver_permission_code="approvals.approve.department",
                approver_scope="REQUEST_DEPARTMENT",
                rejection_behavior="RETURN_TO_REQUESTER",
            )],
        )
    assert exc_info.value.status_code == 422

    steps = configure_workflow_steps(
        db, organization=context["org"], membership=context["manager"],
        actor=context["manager_user"], version_id=version.id,
        steps=[WorkflowStepConfig(
            sequence_number=1, label="Dept Review",
            approver_permission_code="approvals.approve.department",
            approver_scope="REQUEST_DEPARTMENT",
        )],
    )
    assert [step.rejection_behavior for step in steps] == ["REJECT_REQUEST"]
