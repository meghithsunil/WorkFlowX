"""SQLite API coverage for Phase 6 workflow and approval endpoints."""

from __future__ import annotations

import unittest
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register shared metadata
from app.core.rate_limit import limiter
from app.database.base import Base
from app.database.connection import get_db
from app.main import app
from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.identity.models import User
from app.modules.organizations.models import (
    Department,
    DepartmentMembership,
    Organization,
    OrganizationMembership,
)
from app.modules.requests.models import BusinessRequest, RequestType
from app.modules.workflows.models import ApprovalTask, WorkflowRun


class WorkflowAPITests(unittest.TestCase):
    def setUp(self) -> None:
        limiter.reset()
        self.engine = create_engine(
            "sqlite+pysqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        Base.metadata.create_all(self.engine)
        self.previous_overrides = app.dependency_overrides.copy()

        def override_db():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        self.client = TestClient(app)
        self.client.__enter__()
        self.owner = self.create_user("workflow-owner@workflowx-test.com")
        created = self.client.post(
            "/api/v1/organizations",
            json={"name": "Workflow API Co", "company_email": "workflow-api@workflowx-test.com"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.organization_id = UUID(created.json()["id"])
        with Session(self.engine) as db:
            organization = db.get(Organization, self.organization_id)
            organization.status = "active"
            organization.is_active = True
            self.owner_membership = db.scalar(
                select(OrganizationMembership).where(
                    OrganizationMembership.organization_id == self.organization_id,
                    OrganizationMembership.user_id == UUID(self.owner["id"]),
                )
            )
            self.department = Department(
                organization_id=self.organization_id, name="Operations", is_active=True
            )
            db.add(self.department)
            db.flush()
            db.add(DepartmentMembership(
                organization_id=self.organization_id,
                membership_id=self.owner_membership.id,
                department_id=self.department.id,
            ))
            db.commit()
            self.department_id = self.department.id
        self.approver = self.create_user("workflow-approver@workflowx-test.com")
        with Session(self.engine) as db:
            # Base.metadata.create_all() does not execute the Phase 6 migration,
            # so install the same global approver permission catalog entries
            # that the migration seeds before configuring role grants.
            for perm_code, perm_desc in (
                ("approvals.approve.department", "Approve requests assigned through department scope."),
                ("approvals.approve.finance", "Approve requests assigned through organization finance scope."),
            ):
                if db.scalar(select(Permission.id).where(Permission.code == perm_code)) is None:
                    db.add(Permission(code=perm_code, description=perm_desc))
            db.flush()
            membership = OrganizationMembership(
                organization_id=self.organization_id,
                user_id=UUID(self.approver["id"]),
                status="active",
            )
            role = Role(
                organization_id=self.organization_id,
                name="API Department Approver",
                is_system=False,
                is_active=True,
            )
            role.permissions = list(db.scalars(select(Permission).where(
                Permission.code == "approvals.approve.department"
            )).all())
            db.add_all([membership, role])
            db.flush()
            db.add(MembershipRole(
                organization_id=self.organization_id,
                membership_id=membership.id,
                role_id=role.id,
            ))
            db.add(DepartmentMembership(
                organization_id=self.organization_id,
                membership_id=membership.id,
                department_id=self.department_id,
            ))
            db.commit()
        self.request_type_id, self.template_version_id = self.create_request_template()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self.previous_overrides)
        self.engine.dispose()

    def create_user(self, email: str) -> dict[str, str]:
        registered = self.client.post(
            "/api/v1/auth/register",
            json={"name": email.split("@")[0], "email": email, "password": "workflow-api-test-password"},
        )
        self.assertEqual(registered.status_code, 201, registered.text)
        login = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "workflow-api-test-password"},
        )
        self.assertEqual(login.status_code, 200, login.text)
        return {"id": registered.json()["id"], "token": login.json()["access_token"]}

    def auth(self, user: dict[str, str], organization_id: UUID | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {user['token']}"}
        target = organization_id or getattr(self, "organization_id", None)
        if target is not None:
            headers["X-Organization-ID"] = str(target)
        return headers

    def create_request_template(self) -> tuple[UUID, UUID]:
        request_type = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": "purchase", "name": "Purchase"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(request_type.status_code, 201, request_type.text)
        type_id = UUID(request_type.json()["id"])
        with Session(self.engine) as db:
            db.get(RequestType, type_id).approval_required = True
            db.commit()
        template = self.client.post(
            f"/api/v1/organization/request-types/{type_id}/templates",
            json={"request_type_id": str(type_id), "slug": "purchase", "name": "Purchase request"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(template.status_code, 201, template.text)
        draft = self.client.post(
            f"/api/v1/organization/request-templates/{template.json()['id']}/versions",
            json={"form_definition": {"fields": [
                {"id": "purpose", "label": "Purpose", "type": "text", "required": True}
            ]}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(draft.status_code, 201, draft.text)
        published = self.client.post(
            f"/api/v1/organization/request-templates/{template.json()['id']}/versions/{draft.json()['id']}/publish",
            json={}, headers=self.auth(self.owner),
        )
        self.assertEqual(published.status_code, 200, published.text)
        return type_id, UUID(published.json()["id"])

    def create_workflow(self, *, two_steps: bool = False) -> tuple[dict, dict]:
        definition = self.client.post(
            "/api/v1/organization/workflows",
            json={
                "request_type_id": str(self.request_type_id),
                "code": "purchase-approval",
                "name": "Purchase approval",
            },
            headers=self.auth(self.owner),
        )
        self.assertEqual(definition.status_code, 201, definition.text)
        version = self.client.post(
            f"/api/v1/organization/workflows/{definition.json()['id']}/versions",
            headers=self.auth(self.owner),
        )
        self.assertEqual(version.status_code, 201, version.text)
        steps = [{
            "sequence_number": 1,
            "label": "Manager review",
            "approver_permission_code": "approvals.approve.department",
            "approver_scope": "REQUEST_DEPARTMENT",
        }]
        if two_steps:
            # Configure the second step to use the same eligible approver class
            # while retaining sequential task creation coverage.
            steps.append({
                "sequence_number": 2,
                "label": "Second review",
                "approver_permission_code": "approvals.approve.department",
                "approver_scope": "REQUEST_DEPARTMENT",
            })
        configured = self.client.put(
            f"/api/v1/organization/workflow-versions/{version.json()['id']}/steps",
            json={"steps": steps}, headers=self.auth(self.owner),
        )
        self.assertEqual(configured.status_code, 200, configured.text)
        published = self.client.post(
            f"/api/v1/organization/workflow-versions/{version.json()['id']}/publish",
            headers=self.auth(self.owner),
        )
        self.assertEqual(published.status_code, 200, published.text)
        return definition.json(), published.json()

    def create_and_submit_request(self) -> dict:
        response = self.client.post(
            "/api/v1/organization/requests",
            json={
                "template_version_id": str(self.template_version_id),
                "title": "Laptop purchase",
                "form_data": {"purpose": "Engineering work"},
            },
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        submitted = self.client.post(
            f"/api/v1/organization/requests/{response.json()['id']}/submit",
            headers=self.auth(self.owner),
        )
        self.assertEqual(submitted.status_code, 200, submitted.text)
        return submitted.json()

    def test_workflow_management_authorization_and_validation(self) -> None:
        worker = self.create_user("workflow-worker@workflowx-test.com")
        with Session(self.engine) as db:
            db.add(OrganizationMembership(
                organization_id=self.organization_id,
                user_id=UUID(worker["id"]), status="active",
            ))
            db.commit()
        denied = self.client.post(
            "/api/v1/organization/workflows",
            json={"request_type_id": str(self.request_type_id), "code": "w", "name": "Denied"},
            headers=self.auth(worker),
        )
        self.assertEqual(denied.status_code, 403)
        invalid = self.client.post(
            "/api/v1/organization/workflows",
            json={"request_type_id": str(self.request_type_id), "code": "w", "name": "Invalid", "organization_id": str(self.organization_id)},
            headers=self.auth(self.owner),
        )
        self.assertEqual(invalid.status_code, 422)

        definition = self.client.post(
            "/api/v1/organization/workflows",
            json={"request_type_id": str(self.request_type_id), "code": "purchase-approval", "name": "Purchase approval"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(definition.status_code, 201, definition.text)
        listed = self.client.get("/api/v1/organization/workflows", headers=self.auth(self.owner))
        self.assertEqual([item["id"] for item in listed.json()], [definition.json()["id"]])
        updated = self.client.patch(
            f"/api/v1/organization/workflows/{definition.json()['id']}",
            json={"name": "Updated purchase workflow"}, headers=self.auth(self.owner),
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        detail = self.client.get(
            f"/api/v1/organization/workflows/{definition.json()['id']}",
            headers=self.auth(self.owner),
        )
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["name"], "Updated purchase workflow")

    def test_definition_and_version_are_hidden_from_another_tenant(self) -> None:
        definition, _ = self.create_workflow()
        other_user = self.create_user("workflow-other-owner@workflowx-test.com")
        other_org_response = self.client.post(
            "/api/v1/organizations",
            json={"name": "Other Workflow Co", "company_email": "workflow-other@workflowx-test.com"},
            headers=self.auth(other_user, None),
        )
        self.assertEqual(other_org_response.status_code, 201, other_org_response.text)
        other_org_id = UUID(other_org_response.json()["id"])
        with Session(self.engine) as db:
            other = db.get(Organization, other_org_id)
            other.status = "active"
            other.is_active = True
            db.commit()
        response = self.client.get(
            f"/api/v1/organization/workflows/{definition['id']}",
            headers=self.auth(other_user, other_org_id),
        )
        self.assertEqual(response.status_code, 404)

    def test_approval_task_listing_detail_and_successful_approval(self) -> None:
        self.create_workflow()
        request = self.create_and_submit_request()
        headers = self.auth(self.approver)
        tasks = self.client.get("/api/v1/organization/approval-tasks", headers=headers)
        self.assertEqual(tasks.status_code, 200, tasks.text)
        self.assertEqual(tasks.json()["total"], 1)
        task = tasks.json()["items"][0]
        self.assertEqual(task["request"]["id"], request["id"])
        self.assertNotIn("organization_id", task)
        detail = self.client.get(
            f"/api/v1/organization/approval-tasks/{task['id']}", headers=headers
        )
        self.assertEqual(detail.status_code, 200, detail.text)
        approved = self.client.post(
            f"/api/v1/organization/approval-tasks/{task['id']}/approve", headers=headers
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["status"], "APPROVED")
        with Session(self.engine) as db:
            self.assertEqual(db.get(BusinessRequest, UUID(request["id"])).status, "APPROVED")

    def test_rejection_and_withdrawal_endpoints(self) -> None:
        self.create_workflow()
        request = self.create_and_submit_request()
        task = self.client.get(
            "/api/v1/organization/approval-tasks", headers=self.auth(self.approver)
        ).json()["items"][0]
        rejected = self.client.post(
            f"/api/v1/organization/approval-tasks/{task['id']}/reject",
            headers=self.auth(self.approver),
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["status"], "REJECTED")
        with Session(self.engine) as db:
            self.assertEqual(db.get(BusinessRequest, UUID(request["id"])).status, "REJECTED")

        # A separate request is withdrawn after its first task has been opened.
        # The single-step workflow allows withdrawal before the approver acts.
        second_request = self.client.post(
            "/api/v1/organization/requests",
            json={
                "template_version_id": str(self.template_version_id),
                "title": "Another purchase",
                "form_data": {"purpose": "Operations"},
            }, headers=self.auth(self.owner),
        )
        self.assertEqual(second_request.status_code, 201, second_request.text)
        submitted = self.client.post(
            f"/api/v1/organization/requests/{second_request.json()['id']}/submit",
            headers=self.auth(self.owner),
        )
        self.assertEqual(submitted.status_code, 200, submitted.text)
        withdrawn = self.client.post(
            f"/api/v1/organization/requests/{second_request.json()['id']}/withdraw",
            headers=self.auth(self.owner),
        )
        self.assertEqual(withdrawn.status_code, 200, withdrawn.text)
        self.assertEqual(withdrawn.json()["status"], "WITHDRAWN")
        with Session(self.engine) as db:
            request_id = UUID(second_request.json()["id"])
            run = db.scalar(select(WorkflowRun).where(WorkflowRun.request_id == request_id))
            self.assertEqual(run.state, "CANCELLED")
            self.assertEqual(db.scalar(select(ApprovalTask.status).where(
                ApprovalTask.workflow_run_id == run.id
            )), "CANCELLED")

    def test_ineligible_task_is_hidden_and_cannot_be_decided(self) -> None:
        self.create_workflow()
        request = self.create_and_submit_request()
        with Session(self.engine) as db:
            task = db.scalar(select(ApprovalTask).join(
                WorkflowRun,
                (WorkflowRun.organization_id == ApprovalTask.organization_id)
                & (WorkflowRun.id == ApprovalTask.workflow_run_id),
            ).where(WorkflowRun.request_id == UUID(request["id"])))
        worker = self.create_user("workflow-ineligible@workflowx-test.com")
        with Session(self.engine) as db:
            db.add(OrganizationMembership(
                organization_id=self.organization_id,
                user_id=UUID(worker["id"]), status="active",
            ))
            db.commit()
        detail = self.client.get(
            f"/api/v1/organization/approval-tasks/{task.id}", headers=self.auth(worker)
        )
        self.assertEqual(detail.status_code, 404)
        decision = self.client.post(
            f"/api/v1/organization/approval-tasks/{task.id}/approve",
            headers=self.auth(worker),
        )
        self.assertEqual(decision.status_code, 403)

    def _grant_department_request_read(self) -> None:
        with Session(self.engine) as db:
            membership = db.scalar(select(OrganizationMembership).where(
                OrganizationMembership.organization_id == self.organization_id,
                OrganizationMembership.user_id == UUID(self.approver["id"]),
            ))
            role_id = db.scalar(select(MembershipRole.role_id).where(
                MembershipRole.organization_id == self.organization_id,
                MembershipRole.membership_id == membership.id,
            ))
            role = db.get(Role, role_id)
            read_permission = db.scalar(select(Permission).where(
                Permission.code == "requests.read.department"
            ))
            self.assertIsNotNone(read_permission)
            role.permissions.append(read_permission)
            db.commit()

    def _history(self, request_id: str, user: dict[str, str] | None = None):
        return self.client.get(
            f"/api/v1/organization/requests/{request_id}/workflow-history",
            headers=self.auth(user or self.owner),
        )

    def test_complete_sequential_approval_history_is_chronological_and_minimized(self) -> None:
        self.create_workflow(two_steps=True)
        request = self.create_and_submit_request()
        for _ in range(2):
            task = self.client.get(
                "/api/v1/organization/approval-tasks", headers=self.auth(self.approver)
            ).json()["items"][0]
            approved = self.client.post(
                f"/api/v1/organization/approval-tasks/{task['id']}/approve",
                headers=self.auth(self.approver),
            )
            self.assertEqual(approved.status_code, 200, approved.text)

        response = self._history(request["id"])
        self.assertEqual(response.status_code, 200, response.text)
        events = response.json()
        timestamps = [event["occurred_at"] for event in events]
        self.assertEqual(timestamps, sorted(timestamps))
        workflow_events = [
            event for event in events
            if event["task_id"] is not None
            or event["event_type"] in {"RUN_CREATED", "COMPLETED"}
        ]
        self.assertEqual(
            [event["event_type"] for event in workflow_events],
            ["RUN_CREATED", "TASK_CREATED", "APPROVED", "TASK_CREATED", "APPROVED", "COMPLETED"],
        )
        self.assertEqual(
            [event["event_type"] for event in events if event["previous_status"] is not None],
            ["SUBMITTED", "APPROVED"],
        )
        task_created = [event for event in events if event["event_type"] == "TASK_CREATED"]
        self.assertEqual([event["step_sequence_number"] for event in task_created], [1, 2])
        self.assertEqual([event["metadata"]["candidate_count"] for event in task_created], [1, 1])
        self.assertTrue(all(event["actor"]["display_name"] for event in events if event["actor"]))
        for event in events:
            self.assertNotIn("form_data", event)
            self.assertNotIn("reason", event)
            self.assertNotIn("organization_id", event)
            self.assertNotIn("actor_membership_id", event)
            self.assertNotIn("email", event.get("actor") or {})
            self.assertNotIn("password_hash", event)
            self.assertLessEqual(set(event["metadata"]), {"candidate_count"})

    def test_rejection_history_has_terminal_request_and_run_events(self) -> None:
        self.create_workflow()
        request = self.create_and_submit_request()
        task = self.client.get(
            "/api/v1/organization/approval-tasks", headers=self.auth(self.approver)
        ).json()["items"][0]
        rejected = self.client.post(
            f"/api/v1/organization/approval-tasks/{task['id']}/reject",
            headers=self.auth(self.approver),
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        events = self._history(request["id"]).json()
        self.assertIn("REJECTED", [event["event_type"] for event in events])
        self.assertNotIn("COMPLETED", [event["event_type"] for event in events])
        request_rejection = next(
            event for event in events if event["new_status"] == "REJECTED"
        )
        self.assertEqual(request_rejection["previous_status"], "SUBMITTED")
        self.assertEqual(request_rejection["new_status"], "REJECTED")

    def test_withdrawal_history_includes_task_cancellation(self) -> None:
        self.create_workflow()
        request = self.create_and_submit_request()
        withdrawn = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/withdraw",
            headers=self.auth(self.owner),
        )
        self.assertEqual(withdrawn.status_code, 200, withdrawn.text)
        events = self._history(request["id"]).json()
        self.assertIn("CANCELLED", [event["event_type"] for event in events])
        withdrawal = next(event for event in events if event["event_type"] == "WITHDRAWN")
        self.assertEqual(withdrawal["previous_status"], "SUBMITTED")
        self.assertEqual(withdrawal["new_status"], "WITHDRAWN")

    def test_history_allows_requester_and_authorized_department_member_only(self) -> None:
        self.create_workflow()
        request = self.create_and_submit_request()
        self._grant_department_request_read()
        allowed = self._history(request["id"], self.approver)
        self.assertEqual(allowed.status_code, 200, allowed.text)

        worker = self.create_user("workflow-history-denied@workflowx-test.com")
        with Session(self.engine) as db:
            db.add(OrganizationMembership(
                organization_id=self.organization_id,
                user_id=UUID(worker["id"]), status="active",
            ))
            db.commit()
        denied = self._history(request["id"], worker)
        self.assertEqual(denied.status_code, 404)

        other_user = self.create_user("workflow-history-other@workflowx-test.com")
        created_org = self.client.post(
            "/api/v1/organizations",
            json={"name": "History Other Co", "company_email": "history-other@workflowx-test.com"},
            headers=self.auth(other_user),
        )
        self.assertEqual(created_org.status_code, 201, created_org.text)
        other_organization_id = UUID(created_org.json()["id"])
        with Session(self.engine) as db:
            organization = db.get(Organization, other_organization_id)
            organization.status = "active"
            organization.is_active = True
            db.commit()
        foreign = self.client.get(
            f"/api/v1/organization/requests/{request['id']}/workflow-history",
            headers=self.auth(other_user, other_organization_id),
        )
        self.assertEqual(foreign.status_code, 404)

    def test_history_allows_explicit_organization_wide_read_permission(self) -> None:
        self.create_workflow()
        request = self.create_and_submit_request()
        reader = self.create_user("workflow-history-org-reader@workflowx-test.com")
        with Session(self.engine) as db:
            membership = OrganizationMembership(
                organization_id=self.organization_id,
                user_id=UUID(reader["id"]),
                status="active",
            )
            role = Role(
                organization_id=self.organization_id,
                name="Request History Reader",
                is_system=False,
                is_active=True,
            )
            role.permissions = [db.scalar(select(Permission).where(
                Permission.code == "requests.read.all"
            ))]
            db.add_all([membership, role])
            db.flush()
            db.add(MembershipRole(
                organization_id=self.organization_id,
                membership_id=membership.id,
                role_id=role.id,
            ))
            db.commit()
        response = self._history(request["id"], reader)
        self.assertEqual(response.status_code, 200, response.text)

    def test_history_is_empty_for_draft_without_history_records(self) -> None:
        draft = self.client.post(
            "/api/v1/organization/requests",
            json={
                "template_version_id": str(self.template_version_id),
                "title": "Draft request",
                "form_data": {"purpose": "Still drafting"},
            },
            headers=self.auth(self.owner),
        )
        self.assertEqual(draft.status_code, 201, draft.text)
        response = self._history(draft.json()["id"])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), [])

    def test_admin_cancel_request_with_active_workflow_cancels_run_and_tasks(self) -> None:
        self.create_workflow()
        request = self.create_and_submit_request()
        cancelled = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/cancel",
            headers=self.auth(self.owner),
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["status"], "CANCELLED")
        with Session(self.engine) as db:
            run = db.scalar(select(WorkflowRun).where(WorkflowRun.request_id == UUID(request["id"])))
            self.assertIsNotNone(run)
            self.assertEqual(run.state, "CANCELLED")
            task = db.scalar(select(ApprovalTask).where(ApprovalTask.workflow_run_id == run.id))
            self.assertIsNotNone(task)
            self.assertEqual(task.status, "CANCELLED")
        events = self._history(request["id"]).json()
        self.assertIn("CANCELLED", [event["event_type"] for event in events])

    def test_step_configuration_rejects_return_to_requester_with_422(self) -> None:
        definition = self.client.post(
            "/api/v1/organization/workflows",
            json={
                "request_type_id": str(self.request_type_id),
                "code": "reject-policy",
                "name": "Reject Policy",
            },
            headers=self.auth(self.owner),
        )
        self.assertEqual(definition.status_code, 201, definition.text)
        version = self.client.post(
            f"/api/v1/organization/workflows/{definition.json()['id']}/versions",
            headers=self.auth(self.owner),
        )
        self.assertEqual(version.status_code, 201, version.text)
        rejected = self.client.put(
            f"/api/v1/organization/workflow-versions/{version.json()['id']}/steps",
            json={
                "steps": [{
                    "sequence_number": 1,
                    "label": "Dept Review",
                    "approver_permission_code": "approvals.approve.department",
                    "approver_scope": "REQUEST_DEPARTMENT",
                    "rejection_behavior": "RETURN_TO_REQUESTER",
                }]
            },
            headers=self.auth(self.owner),
        )
        self.assertEqual(rejected.status_code, 422, rejected.text)

        accepted = self.client.put(
            f"/api/v1/organization/workflow-versions/{version.json()['id']}/steps",
            json={
                "steps": [{
                    "sequence_number": 1,
                    "label": "Dept Review",
                    "approver_permission_code": "approvals.approve.department",
                    "approver_scope": "REQUEST_DEPARTMENT",
                }]
            },
            headers=self.auth(self.owner),
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["steps"][0]["rejection_behavior"], "REJECT_REQUEST")


if __name__ == "__main__":
    unittest.main()
