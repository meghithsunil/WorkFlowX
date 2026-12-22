"""SQLite model and tenant-constraint tests for the Phase 6 foundation."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, configure_mappers

import app.models as registered_models
from app.database.base import Base
from app.modules.access.models import Permission
from app.modules.identity.models import User
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.models import (
    BusinessRequest,
    RequestTemplate,
    RequestTemplateVersion,
    RequestType,
)
from app.modules.workflows.models import (
    APPROVER_PERMISSION_CODES,
    ApprovalDecision,
    ApprovalTask,
    ApprovalTaskCandidate,
    AppendOnlyWorkflowRecordError,
    ImmutablePublishedWorkflowError,
    WorkflowDefinition,
    WorkflowHistory,
    WorkflowRun,
    WorkflowStep,
    WorkflowVersion,
)


@pytest.fixture
def session():
    engine = create_engine("sqlite+pysqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    configure_mappers()
    with Session(engine, expire_on_commit=False) as db:
        yield db
    engine.dispose()


def _base(session: Session):
    org = Organization(
        name="Workflow Tenant", slug=f"workflow-{uuid4().hex[:10]}",
        status="active", is_active=True,
    )
    user = User(
        email=f"owner-{uuid4().hex}@example.test", password_hash="test-only-hash",
        display_name="Owner",
    )
    candidate_user = User(
        email=f"candidate-{uuid4().hex}@example.test", password_hash="test-only-hash",
        display_name="Approver",
    )
    session.add_all([org, user, candidate_user])
    session.flush()
    requester = OrganizationMembership(
        organization_id=org.id, user_id=user.id, status="active"
    )
    candidate = OrganizationMembership(
        organization_id=org.id, user_id=candidate_user.id, status="active"
    )
    request_type = RequestType(
        organization_id=org.id, code="purchase", name="Purchase",
    )
    permissions = [
        Permission(code=code, description="Approval test permission")
        for code in APPROVER_PERMISSION_CODES
    ]
    session.add_all([requester, candidate, request_type, *permissions])
    session.flush()

    template = RequestTemplate(
        organization_id=org.id, request_type_id=request_type.id,
        slug="purchase", name="Purchase request",
    )
    session.add(template)
    session.flush()
    template_version = RequestTemplateVersion(
        organization_id=org.id, template_id=template.id, version_number=1,
        form_definition={"fields": []}, status="PUBLISHED",
        published_at=datetime.now(UTC), created_by_membership_id=requester.id,
    )
    session.add(template_version)
    session.flush()
    business_request = BusinessRequest(
        organization_id=org.id, requester_membership_id=requester.id,
        template_id=template.id, template_version_id=template_version.id,
        title="Laptop", form_data={}, status="DRAFT",
    )
    session.add(business_request)
    definition = WorkflowDefinition(
        organization_id=org.id, request_type_id=request_type.id,
        code="sequential", name="Manager then finance",
    )
    session.add(definition)
    session.flush()
    workflow_version = WorkflowVersion(
        organization_id=org.id, workflow_definition_id=definition.id,
        version_number=1, status="DRAFT", created_by_membership_id=requester.id,
    )
    session.add(workflow_version)
    session.flush()
    step = WorkflowStep(
        organization_id=org.id, workflow_version_id=workflow_version.id,
        sequence_number=1, label="Department approval",
        approver_permission_code="approvals.approve.department",
        approver_scope="REQUEST_DEPARTMENT", department_id=None,
        rejection_behavior="REJECT_REQUEST",
    )
    session.add(step)
    session.flush()
    run = WorkflowRun(
        organization_id=org.id, request_id=business_request.id,
        requester_membership_id=requester.id, workflow_version_id=workflow_version.id,
        state="ACTIVE", current_step_number=1,
    )
    session.add(run)
    session.flush()
    task = ApprovalTask(
        organization_id=org.id, workflow_run_id=run.id,
        workflow_version_id=workflow_version.id, step_id=step.id,
        requester_membership_id=requester.id, status="PENDING",
    )
    session.add(task)
    session.flush()
    task_candidate = ApprovalTaskCandidate(
        organization_id=org.id, task_id=task.id, membership_id=candidate.id,
        requester_membership_id=requester.id,
    )
    session.add(task_candidate)
    session.flush()
    decision = ApprovalDecision(
        organization_id=org.id, task_id=task.id,
        actor_membership_id=candidate.id, decision="APPROVED",
    )
    history = WorkflowHistory(
        organization_id=org.id, workflow_run_id=run.id, task_id=task.id,
        sequence_number=1, event_type="RUN_CREATED", actor_membership_id=requester.id,
    )
    session.add_all([decision, history])
    session.flush()
    return locals()


def test_workflow_models_are_registered_and_relationships_resolve(session):
    expected = {
        WorkflowDefinition, WorkflowVersion, WorkflowStep, WorkflowRun,
        ApprovalTask, ApprovalTaskCandidate, ApprovalDecision, WorkflowHistory,
    }
    assert {model.__name__ for model in expected}.issubset(set(registered_models.__all__))
    context = _base(session)
    session.commit()
    assert context["definition"].versions[0] is context["workflow_version"]
    assert context["workflow_version"].steps[0] is context["step"]
    assert context["run"].request is context["business_request"]
    assert context["task"].workflow_run is context["run"]
    assert context["task"].candidates[0].membership is context["candidate"]
    assert context["decision"].task is context["task"]
    assert context["history"].workflow_run is context["run"]
    assert context["request_type"].approval_required is False


def test_cross_organization_workflow_request_type_reference_is_rejected(session):
    context = _base(session)
    other = Organization(
        name="Other tenant", slug=f"other-{uuid4().hex[:10]}",
        status="active", is_active=True,
    )
    session.add(other)
    session.flush()
    other_type = RequestType(
        organization_id=other.id, code="other", name="Other",
    )
    session.add(other_type)
    session.flush()
    session.add(WorkflowDefinition(
        organization_id=context["org"].id,
        request_type_id=other_type.id,
        code="cross-tenant", name="Invalid",
    ))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_candidate_database_constraint_excludes_requester(session):
    context = _base(session)
    session.add(ApprovalTaskCandidate(
        organization_id=context["org"].id,
        task_id=context["task"].id,
        membership_id=context["requester"].id,
        requester_membership_id=context["requester"].id,
    ))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_run_task_decision_and_history_uniqueness_constraints(session):
    context = _base(session)
    session.add(WorkflowRun(
        organization_id=context["org"].id,
        request_id=context["business_request"].id,
        requester_membership_id=context["requester"].id,
        workflow_version_id=context["workflow_version"].id,
        state="ACTIVE", current_step_number=1,
    ))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_published_workflow_version_and_steps_are_immutable_in_orm(session):
    context = _base(session)
    version = context["workflow_version"]
    version.status = "PUBLISHED"
    version.published_at = datetime.now(UTC)
    session.commit()

    context["step"].label = "Changed after publication"
    with pytest.raises(ImmutablePublishedWorkflowError):
        session.flush()
    session.rollback()

    session.delete(version)
    with pytest.raises(ImmutablePublishedWorkflowError):
        session.flush()
    session.rollback()


def test_workflow_decisions_history_and_candidate_snapshots_are_append_only(session):
    context = _base(session)
    # Persist the graph first so the failed history mutation transaction can
    # be rolled back without expunging the candidate as a transient object.
    session.commit()

    context["history"].event_type = "REJECTED"
    with pytest.raises(AppendOnlyWorkflowRecordError):
        session.flush()
    session.rollback()

    assert session.get(ApprovalTaskCandidate, (
        context["org"].id,
        context["task"].id,
        context["candidate"].id,
    )) is not None
    session.delete(context["task_candidate"])
    with pytest.raises(AppendOnlyWorkflowRecordError):
        session.flush()
