"""Offline SQLite unit and API tests for Phase 9 analytics endpoints."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.database.base import Base
from app.database.connection import get_db
from app.main import app
from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.analytics.service import sanitize_audit_metadata
from app.modules.identity.models import User
from app.modules.identity.security import create_access_token, hash_password
from app.modules.organizations.models import (
    AuditEvent,
    Department,
    DepartmentMembership,
    Organization,
    OrganizationApplication,
    OrganizationMembership,
)
from app.modules.platform_admin.models import PlatformAdministrator
from app.modules.requests.models import (
    BusinessRequest,
    RequestTemplate,
    RequestTemplateVersion,
    RequestType,
)
from app.modules.workflows.models import (
    ApprovalTask,
    ApprovalTaskCandidate,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStep,
    WorkflowVersion,
)


class AnalyticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @event.listens_for(self.engine, "connect")
        def _fk_on(dbapi_connection, _record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        Base.metadata.create_all(self.engine)

        def override_get_db():
            with Session(self.engine, expire_on_commit=False) as db:
                yield db

        app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(app)

        now = datetime.now(timezone.utc)
        self.now = now

        with Session(self.engine, expire_on_commit=False) as db:
            self.org = Organization(
                name="Acme Corp",
                slug="acme-corp",
                status="active",
                is_active=True,
                created_at=now - timedelta(days=2),
            )
            self.pending_org = Organization(
                name="Pending Co",
                slug="pending-co",
                status="pending_verification",
                is_active=False,
                created_at=now - timedelta(days=1),
            )
            self.suspended_org = Organization(
                name="Suspended LLC",
                slug="suspended-llc",
                status="suspended",
                is_active=False,
                created_at=now - timedelta(days=40),
            )
            db.add_all([self.org, self.pending_org, self.suspended_org])
            db.flush()

            self.owner_user = self._create_user(db, "owner@acme.test", "Owner")
            self.dept_admin_user = self._create_user(db, "dept@acme.test", "Dept Admin")
            self.emp_eng_user = self._create_user(db, "eng@acme.test", "Eng Employee")
            self.emp_fin_user = self._create_user(db, "fin@acme.test", "Fin Employee")
            self.read_only_user = self._create_user(db, "reader@acme.test", "Org Reader")
            self.platform_user = self._create_user(db, "platform@workflowx.test", "Platform Admin")
            self.other_org_user = self._create_user(db, "other@suspended.test", "Other User")

            self.owner_m = self._add_membership(db, self.org.id, self.owner_user.id)
            self.dept_admin_m = self._add_membership(db, self.org.id, self.dept_admin_user.id)
            self.emp_eng_m = self._add_membership(db, self.org.id, self.emp_eng_user.id)
            self.emp_fin_m = self._add_membership(db, self.org.id, self.emp_fin_user.id)
            self.read_only_m = self._add_membership(db, self.org.id, self.read_only_user.id)
            self.other_m = self._add_membership(db, self.suspended_org.id, self.other_org_user.id)

            self.platform_admin = PlatformAdministrator(
                user_id=self.platform_user.id,
                is_active=True,
            )
            db.add(self.platform_admin)
            db.flush()

            perm_codes = (
                "organization.read",
                "organization.members.manage",
                "organization.departments.manage",
                "organization.roles.manage",
                "request_types.manage",
                "request_templates.manage",
                "requests.read.department",
                "requests.read.all",
                "approvals.approve.department",
                "approvals.approve.finance",
            )
            perms = {code: Permission(code=code, description=code) for code in perm_codes}
            db.add_all(perms.values())
            db.flush()

            owner_role = self._create_role(db, self.org.id, "Owner", list(perms.values()))
            dept_role = self._create_role(
                db,
                self.org.id,
                "Department Admin",
                [perms["requests.read.department"], perms["approvals.approve.department"]],
            )
            reader_role = self._create_role(
                db, self.org.id, "Org Reader", [perms["organization.read"]]
            )
            db.add_all(
                [
                    MembershipRole(
                        organization_id=self.org.id,
                        membership_id=self.owner_m.id,
                        role_id=owner_role.id,
                    ),
                    MembershipRole(
                        organization_id=self.org.id,
                        membership_id=self.dept_admin_m.id,
                        role_id=dept_role.id,
                    ),
                    MembershipRole(
                        organization_id=self.org.id,
                        membership_id=self.read_only_m.id,
                        role_id=reader_role.id,
                    ),
                ]
            )

            self.dept_eng = Department(organization_id=self.org.id, name="Engineering", is_active=True)
            self.dept_fin = Department(organization_id=self.org.id, name="Finance", is_active=True)
            self.dept_old = Department(organization_id=self.org.id, name="Archived", is_active=False)
            db.add_all([self.dept_eng, self.dept_fin, self.dept_old])
            db.flush()

            db.add(
                DepartmentMembership(
                    organization_id=self.org.id,
                    membership_id=self.dept_admin_m.id,
                    department_id=self.dept_eng.id,
                )
            )

            self.req_type = RequestType(
                organization_id=self.org.id,
                code="leave",
                name="Leave",
                approval_required=True,
                is_active=True,
            )
            db.add(self.req_type)
            db.flush()

            self.tpl = RequestTemplate(
                organization_id=self.org.id,
                request_type_id=self.req_type.id,
                slug="leave-form",
                name="Leave Form",
                is_active=True,
            )
            db.add(self.tpl)
            db.flush()

            self.tpl_ver = RequestTemplateVersion(
                organization_id=self.org.id,
                template_id=self.tpl.id,
                version_number=1,
                form_definition={"fields": []},
                status="PUBLISHED",
                created_by_membership_id=self.owner_m.id,
                published_at=now - timedelta(days=5),
            )
            db.add(self.tpl_ver)
            db.flush()

            # Requests in Engineering
            self.req_eng_approved = BusinessRequest(
                organization_id=self.org.id,
                requester_membership_id=self.emp_eng_m.id,
                department_id=self.dept_eng.id,
                template_id=self.tpl.id,
                template_version_id=self.tpl_ver.id,
                title="Eng Approved Leave",
                form_data={"secret_note": "must-not-leak"},
                status="APPROVED",
                created_at=now - timedelta(days=2),
                submitted_at=now - timedelta(hours=10),
                closed_at=now - timedelta(hours=4),  # 6.0 hours
            )
            self.req_eng_submitted = BusinessRequest(
                organization_id=self.org.id,
                requester_membership_id=self.emp_eng_m.id,
                department_id=self.dept_eng.id,
                template_id=self.tpl.id,
                template_version_id=self.tpl_ver.id,
                title="Eng Pending Leave",
                form_data={},
                status="SUBMITTED",
                created_at=now - timedelta(days=1),
                submitted_at=now - timedelta(hours=3),
            )
            # Request in Finance (must NOT be visible to Eng employee or Eng dept admin)
            self.req_fin_rejected = BusinessRequest(
                organization_id=self.org.id,
                requester_membership_id=self.emp_fin_m.id,
                department_id=self.dept_fin.id,
                template_id=self.tpl.id,
                template_version_id=self.tpl_ver.id,
                title="Fin Rejected Leave",
                form_data={},
                status="REJECTED",
                created_at=now - timedelta(days=1),
                submitted_at=now - timedelta(hours=8),
                closed_at=now - timedelta(hours=6),  # 2.0 hours
            )
            # Draft by Owner (no department)
            self.req_owner_draft = BusinessRequest(
                organization_id=self.org.id,
                requester_membership_id=self.owner_m.id,
                department_id=None,
                template_id=self.tpl.id,
                template_version_id=self.tpl_ver.id,
                title="Owner Draft",
                form_data={},
                status="DRAFT",
                created_at=now - timedelta(days=20),
            )
            db.add_all(
                [
                    self.req_eng_approved,
                    self.req_eng_submitted,
                    self.req_fin_rejected,
                    self.req_owner_draft,
                ]
            )
            db.flush()

            # Workflow + tasks for turnaround verification
            wf_def = WorkflowDefinition(
                organization_id=self.org.id,
                request_type_id=self.req_type.id,
                code="leave-wf",
                name="Leave WF",
                is_active=True,
            )
            db.add(wf_def)
            db.flush()
            wf_ver = WorkflowVersion(
                organization_id=self.org.id,
                workflow_definition_id=wf_def.id,
                version_number=1,
                status="DRAFT",
                created_by_membership_id=self.owner_m.id,
            )
            db.add(wf_ver)
            db.flush()
            wf_step = WorkflowStep(
                organization_id=self.org.id,
                workflow_version_id=wf_ver.id,
                sequence_number=1,
                label="Manager Approval",
                approver_permission_code="approvals.approve.department",
                approver_scope="REQUEST_DEPARTMENT",
            )
            db.add(wf_step)
            db.flush()
            wf_ver.status = "PUBLISHED"
            wf_ver.published_at = now - timedelta(days=5)
            db.flush()

            run_eng = WorkflowRun(
                organization_id=self.org.id,
                request_id=self.req_eng_approved.id,
                workflow_version_id=wf_ver.id,
                requester_membership_id=self.emp_eng_m.id,
                state="APPROVED",
                current_step_number=1,
                started_at=now - timedelta(hours=10),
                closed_at=now - timedelta(hours=4),
            )
            run_fin = WorkflowRun(
                organization_id=self.org.id,
                request_id=self.req_fin_rejected.id,
                workflow_version_id=wf_ver.id,
                requester_membership_id=self.emp_fin_m.id,
                state="REJECTED",
                current_step_number=1,
                started_at=now - timedelta(hours=8),
                closed_at=now - timedelta(hours=6),
            )
            db.add_all([run_eng, run_fin])
            db.flush()

            task_eng = ApprovalTask(
                organization_id=self.org.id,
                workflow_run_id=run_eng.id,
                workflow_version_id=wf_ver.id,
                step_id=wf_step.id,
                requester_membership_id=self.emp_eng_m.id,
                status="APPROVED",
                created_at=now - timedelta(hours=10),
                decided_at=now - timedelta(hours=6),  # 4.0 hours
            )
            task_fin = ApprovalTask(
                organization_id=self.org.id,
                workflow_run_id=run_fin.id,
                workflow_version_id=wf_ver.id,
                step_id=wf_step.id,
                requester_membership_id=self.emp_fin_m.id,
                status="PENDING",
                created_at=now - timedelta(hours=2),
            )
            db.add_all([task_eng, task_fin])
            db.flush()

            # Dept admin is candidate ONLY for task_eng
            db.add(
                ApprovalTaskCandidate(
                    organization_id=self.org.id,
                    task_id=task_eng.id,
                    membership_id=self.dept_admin_m.id,
                    requester_membership_id=self.emp_eng_m.id,
                )
            )

            # Platform applications + audit event with disallowed metadata
            db.add_all(
                [
                    OrganizationApplication(
                        company_name="App Pending",
                        company_email="p@app.test",
                        applicant_user_id=self.emp_eng_user.id,
                        applicant_name="P",
                        applicant_email="pa@app.test",
                        status="PENDING",
                    ),
                    OrganizationApplication(
                        company_name="App Approved",
                        company_email="a@app.test",
                        applicant_user_id=self.owner_user.id,
                        applicant_name="A",
                        applicant_email="aa@app.test",
                        status="APPROVED",
                        reviewed_at=now - timedelta(days=1),
                        reviewed_by_platform_admin_id=self.platform_admin.id,
                        organization_id=self.org.id,
                    ),
                    OrganizationApplication(
                        company_name="App Rejected",
                        company_email="r@app.test",
                        applicant_user_id=self.emp_fin_user.id,
                        applicant_name="R",
                        applicant_email="ra@app.test",
                        status="REJECTED",
                        reviewed_at=now - timedelta(days=1),
                        reviewed_by_platform_admin_id=self.platform_admin.id,
                        rejection_reason="Incomplete docs",
                    ),
                    AuditEvent(
                        organization_id=self.org.id,
                        actor_user_id=self.platform_user.id,
                        action="organization.activated",
                        entity_type="organization",
                        entity_id=str(self.org.id),
                        metadata_json=json.dumps(
                            {
                                "status": "active",
                                "password": "secret-should-be-stripped",
                                "email": "private@example.com",
                                "form_data": "nope",
                            }
                        ),
                    ),
                ]
            )
            db.commit()

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.engine.dispose()

    def _create_user(self, db: Session, email: str, name: str) -> User:
        user = User(
            display_name=name,
            email=email,
            password_hash=hash_password("StrongTestPass123!"),
            is_active=True,
            email_verified=True,
        )
        db.add(user)
        db.flush()
        return user

    def _add_membership(
        self, db: Session, org_id, user_id
    ) -> OrganizationMembership:
        m = OrganizationMembership(
            organization_id=org_id, user_id=user_id, status="active"
        )
        db.add(m)
        db.flush()
        return m

    def _create_role(self, db: Session, org_id, name: str, perms: list[Permission]) -> Role:
        role = Role(
            organization_id=org_id,
            name=name,
            is_system=(name == "Owner"),
            is_active=True,
            permissions=perms,
        )
        db.add(role)
        db.flush()
        return role

    def _headers(self, user: User, org_id=None) -> dict[str, str]:
        token = create_access_token(user.id)
        headers = {"Authorization": f"Bearer {token}"}
        if org_id is not None:
            headers["X-Organization-ID"] = str(org_id)
        return headers

    def test_employee_sees_only_own_requests(self) -> None:
        res = self.client.get(
            "/api/v1/organization/analytics/summary?days=7",
            headers=self._headers(self.emp_eng_user, self.org.id),
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data["scope"], "self")
        self.assertEqual(data["days"], 7)
        self.assertEqual(data["total_requests"], 2)
        self.assertEqual(data["requests_by_status"]["APPROVED"], 1)
        self.assertEqual(data["requests_by_status"]["SUBMITTED"], 1)
        self.assertEqual(data["requests_by_status"]["REJECTED"], 0)
        self.assertEqual(data["department_breakdown"], [])
        self.assertIsNone(data["approval_summary"])
        self.assertIsNone(data["avg_approval_turnaround_hours"])
        self.assertEqual(data["avg_resolution_hours"], 6.0)
        self.assertEqual(len(data["daily_request_trend"]), 7)
        self.assertEqual(
            data["org_counts"],
            {
                "members": None,
                "active_departments": None,
                "roles": None,
                "workflows": None,
                "templates": None,
            },
        )
        self.assertNotIn("secret_note", res.text)

    def test_department_admin_does_not_receive_org_wide_totals(self) -> None:
        res = self.client.get(
            "/api/v1/organization/analytics/summary?days=30",
            headers=self._headers(self.dept_admin_user, self.org.id),
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data["scope"], "department")
        self.assertEqual(data["total_requests"], 2)
        self.assertEqual(data["requests_by_status"]["REJECTED"], 0)
        self.assertEqual(len(data["department_breakdown"]), 1)
        self.assertEqual(data["department_breakdown"][0]["department_name"], "Engineering")
        # Candidate-only approval task summary: task_eng only (not task_fin)
        self.assertEqual(
            data["approval_summary"],
            {
                "pending": 0,
                "approved": 1,
                "rejected": 0,
                "cancelled": 0,
                "avg_turnaround_hours": 4.0,
            },
        )

    def test_owner_receives_org_level_totals_and_counts(self) -> None:
        res = self.client.get(
            "/api/v1/organization/analytics/summary?days=30",
            headers=self._headers(self.owner_user, self.org.id),
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data["scope"], "organization")
        self.assertEqual(data["total_requests"], 4)
        self.assertEqual(data["requests_by_status"]["APPROVED"], 1)
        self.assertEqual(data["requests_by_status"]["SUBMITTED"], 1)
        self.assertEqual(data["requests_by_status"]["REJECTED"], 1)
        self.assertEqual(data["requests_by_status"]["DRAFT"], 1)
        # Resolution average: (6.0 + 2.0) / 2 = 4.0 hours
        self.assertEqual(data["avg_resolution_hours"], 4.0)
        self.assertEqual(data["avg_approval_turnaround_hours"], 4.0)
        self.assertEqual(data["approval_summary"]["pending"], 1)
        self.assertEqual(data["approval_summary"]["approved"], 1)
        # Org resource counts
        self.assertEqual(data["org_counts"]["members"], 5)
        self.assertEqual(data["org_counts"]["active_departments"], 2)
        self.assertEqual(data["org_counts"]["roles"], 3)
        self.assertEqual(data["org_counts"]["workflows"], 1)
        self.assertEqual(data["org_counts"]["templates"], 1)
        # 20-day-old owner draft included in 30-day trend
        self.assertEqual(sum(item["count"] for item in data["daily_request_trend"]), 4)
        self.assertEqual(len(data["daily_request_trend"]), 30)

    def test_permission_gated_org_counts_partial(self) -> None:
        res = self.client.get(
            "/api/v1/organization/analytics/summary?days=7",
            headers=self._headers(self.read_only_user, self.org.id),
        )
        self.assertEqual(res.status_code, 200, res.text)
        counts = res.json()["org_counts"]
        self.assertEqual(counts["active_departments"], 2)
        self.assertIsNone(counts["members"])
        self.assertIsNone(counts["roles"])
        self.assertIsNone(counts["workflows"])
        self.assertIsNone(counts["templates"])

    def test_empty_employee_dataset(self) -> None:
        res = self.client.get(
            "/api/v1/organization/analytics/summary?days=90",
            headers=self._headers(self.read_only_user, self.org.id),
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data["total_requests"], 0)
        self.assertIsNone(data["avg_resolution_hours"])
        self.assertEqual(len(data["daily_request_trend"]), 90)
        self.assertTrue(all(item["count"] == 0 for item in data["daily_request_trend"]))

    def test_platform_analytics_authorized_and_sanitized(self) -> None:
        res = self.client.get(
            "/api/v1/platform/analytics/summary?days=30",
            headers=self._headers(self.platform_user),
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data["total_organizations"], 3)
        self.assertEqual(
            data["organizations_by_status"],
            {"pending_verification": 1, "active": 1, "suspended": 1},
        )
        self.assertEqual(data["total_applications"], 3)
        self.assertEqual(
            data["applications_by_status"],
            {"PENDING": 1, "APPROVED": 1, "REJECTED": 1},
        )
        self.assertEqual(len(data["daily_organization_trend"]), 30)
        # 2 orgs created within last 30 days (40-day-old suspended org excluded)
        self.assertEqual(sum(item["count"] for item in data["daily_organization_trend"]), 2)
        self.assertEqual(len(data["recent_audit_events"]), 1)
        meta = data["recent_audit_events"][0]["metadata"]
        self.assertEqual(meta, {"status": "active"})
        self.assertNotIn("secret-should-be-stripped", res.text)
        self.assertNotIn("private@example.com", res.text)
        self.assertNotIn("form_data", meta)

    def test_platform_analytics_rejects_unauthorized(self) -> None:
        res_unauth = self.client.get("/api/v1/platform/analytics/summary")
        self.assertEqual(res_unauth.status_code, 401)

        res_forbidden = self.client.get(
            "/api/v1/platform/analytics/summary",
            headers=self._headers(self.owner_user),
        )
        self.assertEqual(res_forbidden.status_code, 403)

    def test_date_range_validation(self) -> None:
        res_bad_org = self.client.get(
            "/api/v1/organization/analytics/summary?days=15",
            headers=self._headers(self.owner_user, self.org.id),
        )
        self.assertEqual(res_bad_org.status_code, 422)

        res_bad_platform = self.client.get(
            "/api/v1/platform/analytics/summary?days=365",
            headers=self._headers(self.platform_user),
        )
        self.assertEqual(res_bad_platform.status_code, 422)

    def test_sanitize_audit_metadata_unit(self) -> None:
        self.assertEqual(sanitize_audit_metadata("not-json"), {})
        self.assertEqual(sanitize_audit_metadata(None), {})
        self.assertEqual(
            sanitize_audit_metadata(
                json.dumps(
                    {
                        "status": "suspended",
                        "department_id": "dept-1",
                        "token": "abc",
                        "password": "xyz",
                        "nested": {"a": 1},
                    }
                )
            ),
            {"status": "suspended", "department_id": "dept-1"},
        )


if __name__ == "__main__":
    unittest.main()
