"""Offline unit and API tests for Phase 7 in-app notifications."""

from __future__ import annotations

import unittest
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.database.base import Base
from app.database.connection import get_db
from app.database.types import utc_now
from app.main import app
from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.identity.models import User
from app.modules.identity.security import create_access_token, hash_password
from app.modules.notifications.models import Notification
from app.modules.notifications.service import (
    NotificationServiceError,
    create_notifications,
)
from app.modules.organizations.models import (
    Department,
    DepartmentMembership,
    Organization,
    OrganizationMembership,
)
from app.modules.requests.models import (
    RequestTemplate,
    RequestTemplateVersion,
    RequestType,
)


class NotificationsTests(unittest.TestCase):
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
            with Session(self.engine) as db:
                yield db

        app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(app)

        with Session(self.engine) as db:
            self.org = Organization(
                name="Notify Corp",
                slug="notify-corp",
                status="active",
                is_active=True,
            )
            self.other_org = Organization(
                name="Other Corp",
                slug="other-corp",
                status="active",
                is_active=True,
            )
            self.requester_user = self._create_user(db, "requester@notify.test", "Requester")
            self.approver_user = self._create_user(db, "approver@notify.test", "Approver")
            self.finance_user = self._create_user(db, "finance@notify.test", "Finance")
            self.admin_user = self._create_user(db, "admin@notify.test", "Admin")
            self.outsider_user = self._create_user(db, "outsider@other.test", "Outsider")
            db.add_all([self.org, self.other_org])
            db.flush()

            self.requester_m = self._add_membership(db, self.org.id, self.requester_user.id)
            self.approver_m = self._add_membership(db, self.org.id, self.approver_user.id)
            self.finance_m = self._add_membership(db, self.org.id, self.finance_user.id)
            self.admin_m = self._add_membership(db, self.org.id, self.admin_user.id)
            self.outsider_m = self._add_membership(db, self.other_org.id, self.outsider_user.id)

            perms = {
                code: Permission(code=code, description=code)
                for code in (
                    "request_types.manage",
                    "requests.cancel",
                    "requests.read.all",
                    "approvals.approve.department",
                    "approvals.approve.finance",
                )
            }
            db.add_all(perms.values())
            db.flush()

            admin_role = Role(organization_id=self.org.id, name="Admin", is_active=True)
            dept_role = Role(organization_id=self.org.id, name="Dept Approver", is_active=True)
            fin_role = Role(organization_id=self.org.id, name="Finance Approver", is_active=True)
            db.add_all([admin_role, dept_role, fin_role])
            db.flush()

            admin_role.permissions.extend(
                [perms["request_types.manage"], perms["requests.cancel"], perms["requests.read.all"]]
            )
            dept_role.permissions.append(perms["approvals.approve.department"])
            fin_role.permissions.append(perms["approvals.approve.finance"])
            db.add_all([
                MembershipRole(organization_id=self.org.id, membership_id=self.admin_m.id, role_id=admin_role.id),
                MembershipRole(organization_id=self.org.id, membership_id=self.approver_m.id, role_id=dept_role.id),
                MembershipRole(organization_id=self.org.id, membership_id=self.finance_m.id, role_id=fin_role.id),
            ])

            self.dept = Department(organization_id=self.org.id, name="Engineering", is_active=True)
            db.add(self.dept)
            db.flush()
            db.add_all([
                DepartmentMembership(organization_id=self.org.id, membership_id=self.requester_m.id, department_id=self.dept.id),
                DepartmentMembership(organization_id=self.org.id, membership_id=self.approver_m.id, department_id=self.dept.id),
            ])

            self.request_type = RequestType(
                organization_id=self.org.id,
                code="purchase",
                name="Purchase",
                is_active=True,
                approval_required=True,
            )
            db.add(self.request_type)
            db.flush()
            template = RequestTemplate(
                organization_id=self.org.id,
                request_type_id=self.request_type.id,
                slug="purchase-tpl",
                name="Purchase Template",
                is_active=True,
            )
            db.add(template)
            db.flush()
            self.template_version = RequestTemplateVersion(
                organization_id=self.org.id,
                template_id=template.id,
                version_number=1,
                form_definition={
                    "fields": [{"id": "secret_note", "label": "Secret", "type": "text", "required": True}]
                },
                status="PUBLISHED",
                published_at=utc_now(),
                created_by_membership_id=self.admin_m.id,
            )
            db.add(self.template_version)
            db.commit()

            self.org_id = self.org.id
            self.other_org_id = self.other_org.id
            self.requester_m_id = self.requester_m.id
            self.approver_m_id = self.approver_m.id
            self.finance_m_id = self.finance_m.id
            self.admin_m_id = self.admin_m.id
            self.outsider_m_id = self.outsider_m.id
            self.requester_uid = self.requester_user.id
            self.approver_uid = self.approver_user.id
            self.finance_uid = self.finance_user.id
            self.admin_uid = self.admin_user.id
            self.outsider_uid = self.outsider_user.id
            self.request_type_id = self.request_type.id
            self.template_version_id = self.template_version.id

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.engine.dispose()

    def _create_user(self, db: Session, email: str, name: str) -> User:
        user = User(
            email=email,
            password_hash=hash_password("StrongPassword123!"),
            display_name=name,
            is_active=True,
            email_verified=True,
        )
        db.add(user)
        db.flush()
        return user

    def _add_membership(self, db: Session, org_id: UUID, user_id: UUID) -> OrganizationMembership:
        m = OrganizationMembership(organization_id=org_id, user_id=user_id, status="active")
        db.add(m)
        db.flush()
        return m

    def _headers(self, user_id: UUID, org_id: UUID | None = None) -> dict[str, str]:
        token = create_access_token(user_id)
        return {
            "Authorization": f"Bearer {token}",
            "X-Organization-ID": str(org_id or self.org_id),
        }

    def _setup_published_workflow(self, *, two_steps: bool = True) -> None:
        d = self.client.post(
            "/api/v1/organization/workflows",
            json={"request_type_id": str(self.request_type_id), "code": "wf-notify", "name": "Notify WF"},
            headers=self._headers(self.admin_uid),
        )
        self.assertEqual(d.status_code, 201, d.text)
        v = self.client.post(
            f"/api/v1/organization/workflows/{d.json()['id']}/versions",
            headers=self._headers(self.admin_uid),
        )
        self.assertEqual(v.status_code, 201, v.text)
        steps = [{
            "sequence_number": 1,
            "label": "Dept Review",
            "approver_permission_code": "approvals.approve.department",
            "approver_scope": "REQUEST_DEPARTMENT",
        }]
        if two_steps:
            steps.append({
                "sequence_number": 2,
                "label": "Finance Review",
                "approver_permission_code": "approvals.approve.finance",
                "approver_scope": "ORGANIZATION",
            })
        cfg = self.client.put(
            f"/api/v1/organization/workflow-versions/{v.json()['id']}/steps",
            json={"steps": steps},
            headers=self._headers(self.admin_uid),
        )
        self.assertEqual(cfg.status_code, 200, cfg.text)
        pub = self.client.post(
            f"/api/v1/organization/workflow-versions/{v.json()['id']}/publish",
            headers=self._headers(self.admin_uid),
        )
        self.assertEqual(pub.status_code, 200, pub.text)

    def _create_and_submit(self, title: str = "Laptop Purchase") -> dict:
        draft = self.client.post(
            "/api/v1/organization/requests",
            json={
                "template_version_id": str(self.template_version_id),
                "title": title,
                "form_data": {"secret_note": "CONFIDENTIAL-FORM-PAYLOAD-DO-NOT-LEAK"},
            },
            headers=self._headers(self.requester_uid),
        )
        self.assertEqual(draft.status_code, 201, draft.text)
        sub = self.client.post(
            f"/api/v1/organization/requests/{draft.json()['id']}/submit",
            headers=self._headers(self.requester_uid),
        )
        self.assertEqual(sub.status_code, 200, sub.text)
        return sub.json()

    def test_service_creation_rejects_cross_tenant_recipient_and_deduplicates(self) -> None:
        with Session(self.engine) as db:
            with self.assertRaises(NotificationServiceError):
                create_notifications(
                    db,
                    organization_id=self.org_id,
                    recipient_membership_ids=[self.outsider_m_id],
                    event_type="APPROVAL_TASK_ASSIGNED",
                    title="Test",
                    message="Cross-tenant should fail",
                )
            created = create_notifications(
                db,
                organization_id=self.org_id,
                recipient_membership_ids=[self.approver_m_id, self.approver_m_id],
                event_type="APPROVAL_TASK_ASSIGNED",
                title="Test",
                message="Deduplicated recipient",
            )
            self.assertEqual(len(created), 1)
            db.commit()

    def test_inbox_pagination_unread_count_read_and_isolation(self) -> None:
        with Session(self.engine) as db:
            for i in range(3):
                create_notifications(
                    db,
                    organization_id=self.org_id,
                    recipient_membership_ids=[self.approver_m_id],
                    event_type="APPROVAL_TASK_ASSIGNED",
                    title=f"Task {i}",
                    message=f"Notification message {i}",
                )
            db.commit()

        count_res = self.client.get(
            "/api/v1/organization/notifications/unread-count",
            headers=self._headers(self.approver_uid),
        )
        self.assertEqual(count_res.status_code, 200)
        self.assertEqual(count_res.json(), {"unread_count": 3})

        page1 = self.client.get(
            "/api/v1/organization/notifications?page=1&page_size=2",
            headers=self._headers(self.approver_uid),
        )
        self.assertEqual(page1.status_code, 200)
        body1 = page1.json()
        self.assertEqual(body1["total"], 3)
        self.assertEqual(body1["unread_count"], 3)
        self.assertEqual(len(body1["items"]), 2)

        first_id = body1["items"][0]["id"]

        # Another member in same org and an outsider in another org get 404 on mark-read
        self.assertEqual(
            self.client.post(
                f"/api/v1/organization/notifications/{first_id}/read",
                headers=self._headers(self.requester_uid),
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/organization/notifications/{first_id}/read",
                headers=self._headers(self.outsider_uid, self.other_org_id),
            ).status_code,
            404,
        )

        # Mark one as read (and verify idempotency)
        r1 = self.client.post(
            f"/api/v1/organization/notifications/{first_id}/read",
            headers=self._headers(self.approver_uid),
        )
        self.assertEqual(r1.status_code, 200)
        first_read_at = r1.json()["read_at"]
        self.assertIsNotNone(first_read_at)

        r2 = self.client.post(
            f"/api/v1/organization/notifications/{first_id}/read",
            headers=self._headers(self.approver_uid),
        )
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["read_at"], first_read_at)

        unread_page = self.client.get(
            "/api/v1/organization/notifications?unread_only=true",
            headers=self._headers(self.approver_uid),
        )
        self.assertEqual(unread_page.json()["total"], 2)
        self.assertEqual(unread_page.json()["unread_count"], 2)

        # Mark all as read (and verify idempotency)
        ra1 = self.client.post(
            "/api/v1/organization/notifications/read-all",
            headers=self._headers(self.approver_uid),
        )
        self.assertEqual(ra1.status_code, 200)
        self.assertEqual(ra1.json(), {"marked_read": 2, "unread_count": 0})

        ra2 = self.client.post(
            "/api/v1/organization/notifications/read-all",
            headers=self._headers(self.approver_uid),
        )
        self.assertEqual(ra2.status_code, 200)
        self.assertEqual(ra2.json(), {"marked_read": 0, "unread_count": 0})

    def test_unauthenticated_cross_org_and_invalid_notification_ids(self) -> None:
        from uuid import uuid4

        random_id = uuid4()

        # Unauthenticated requests are rejected (401) across all 4 endpoints
        self.assertEqual(self.client.get("/api/v1/organization/notifications").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/organization/notifications/unread-count").status_code, 401)
        self.assertEqual(self.client.post(f"/api/v1/organization/notifications/{random_id}/read").status_code, 401)
        self.assertEqual(self.client.post("/api/v1/organization/notifications/read-all").status_code, 401)

        # Authenticated user cannot query another organization's inbox (404)
        self.assertEqual(
            self.client.get(
                "/api/v1/organization/notifications",
                headers=self._headers(self.approver_uid, self.other_org_id),
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/organization/notifications/unread-count",
                headers=self._headers(self.approver_uid, self.other_org_id),
            ).status_code,
            404,
        )

        # Non-existent UUID returns 404; malformed UUID returns 422
        self.assertEqual(
            self.client.post(
                f"/api/v1/organization/notifications/{random_id}/read",
                headers=self._headers(self.approver_uid),
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/organization/notifications/not-a-uuid/read",
                headers=self._headers(self.approver_uid),
            ).status_code,
            422,
        )

    def test_workflow_approval_progression_notifications_and_no_form_leak(self) -> None:
        self._setup_published_workflow(two_steps=True)
        req = self._create_and_submit("MacBook Pro")

        # Approver 1 receives APPROVAL_TASK_ASSIGNED without form payload
        approver_inbox = self.client.get(
            "/api/v1/organization/notifications",
            headers=self._headers(self.approver_uid),
        ).json()
        self.assertEqual(approver_inbox["total"], 1)
        self.assertEqual(approver_inbox["items"][0]["event_type"], "APPROVAL_TASK_ASSIGNED")
        self.assertNotIn("CONFIDENTIAL-FORM-PAYLOAD", approver_inbox["items"][0]["message"])

        # Step 1 approved -> finance receives APPROVAL_TASK_ASSIGNED
        task1 = self.client.get(
            "/api/v1/organization/approval-tasks",
            headers=self._headers(self.approver_uid),
        ).json()["items"][0]
        self.assertEqual(
            self.client.post(
                f"/api/v1/organization/approval-tasks/{task1['id']}/approve",
                headers=self._headers(self.approver_uid),
            ).status_code,
            200,
        )
        # Retried decision fails with 409 and does not duplicate notifications
        self.assertEqual(
            self.client.post(
                f"/api/v1/organization/approval-tasks/{task1['id']}/approve",
                headers=self._headers(self.approver_uid),
            ).status_code,
            409,
        )

        fin_inbox = self.client.get(
            "/api/v1/organization/notifications",
            headers=self._headers(self.finance_uid),
        ).json()
        self.assertEqual(fin_inbox["total"], 1)
        self.assertEqual(fin_inbox["items"][0]["event_type"], "APPROVAL_TASK_ASSIGNED")

        # Step 2 approved -> requester receives REQUEST_APPROVED
        task2 = self.client.get(
            "/api/v1/organization/approval-tasks",
            headers=self._headers(self.finance_uid),
        ).json()["items"][0]
        self.assertEqual(
            self.client.post(
                f"/api/v1/organization/approval-tasks/{task2['id']}/approve",
                headers=self._headers(self.finance_uid),
            ).status_code,
            200,
        )
        req_inbox = self.client.get(
            "/api/v1/organization/notifications",
            headers=self._headers(self.requester_uid),
        ).json()
        self.assertEqual(req_inbox["total"], 1)
        self.assertEqual(req_inbox["items"][0]["event_type"], "REQUEST_APPROVED")
        self.assertEqual(req_inbox["items"][0]["request_id"], req["id"])

    def test_rejection_withdrawal_and_admin_cancellation_notifications(self) -> None:
        self._setup_published_workflow(two_steps=False)

        # 1. Rejection -> requester receives REQUEST_REJECTED
        r1 = self._create_and_submit("Rejected Request")
        t1 = self.client.get(
            "/api/v1/organization/approval-tasks",
            headers=self._headers(self.approver_uid),
        ).json()["items"][0]
        self.assertEqual(
            self.client.post(
                f"/api/v1/organization/approval-tasks/{t1['id']}/reject",
                headers=self._headers(self.approver_uid),
            ).status_code,
            200,
        )

        # 2. Withdrawal -> pending approver receives REQUEST_WITHDRAWN (repeated withdraw 409)
        r2 = self._create_and_submit("Withdrawn Request")
        self.assertEqual(
            self.client.post(
                f"/api/v1/organization/requests/{r2['id']}/withdraw",
                headers=self._headers(self.requester_uid),
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/organization/requests/{r2['id']}/withdraw",
                headers=self._headers(self.requester_uid),
            ).status_code,
            409,
        )

        # 3. Admin cancellation -> pending approver AND requester receive REQUEST_CANCELLED
        r3 = self._create_and_submit("Cancelled Request")
        self.assertEqual(
            self.client.post(
                f"/api/v1/organization/requests/{r3['id']}/cancel",
                headers=self._headers(self.admin_uid),
            ).status_code,
            200,
        )

        req_events = [
            (item["request_id"], item["event_type"])
            for item in self.client.get(
                "/api/v1/organization/notifications",
                headers=self._headers(self.requester_uid),
            ).json()["items"]
        ]
        self.assertIn((r1["id"], "REQUEST_REJECTED"), req_events)
        self.assertIn((r3["id"], "REQUEST_CANCELLED"), req_events)

        app_events = [
            (item["request_id"], item["event_type"])
            for item in self.client.get(
                "/api/v1/organization/notifications",
                headers=self._headers(self.approver_uid),
            ).json()["items"]
        ]
        self.assertIn((r2["id"], "REQUEST_WITHDRAWN"), app_events)
        self.assertIn((r3["id"], "REQUEST_CANCELLED"), app_events)
        self.assertEqual(app_events.count((r2["id"], "REQUEST_WITHDRAWN")), 1)

    def test_transaction_rollback_discards_queued_notifications(self) -> None:
        self._setup_published_workflow(two_steps=False)
        req = self._create_and_submit("Rollback Request")
        task = self.client.get(
            "/api/v1/organization/approval-tasks",
            headers=self._headers(self.approver_uid),
        ).json()["items"][0]

        with Session(self.engine) as db:
            before_count = db.scalar(select(func.count()).select_from(Notification))

        from app.modules.workflows import service as workflow_service

        orig_record_audit = workflow_service._record_audit

        def fail_on_approval(db, *, action, **kwargs):
            if action == "business_request.status_changed":
                raise RuntimeError("injected rollback failure")
            return orig_record_audit(db, action=action, **kwargs)

        workflow_service._record_audit = fail_on_approval
        try:
            with self.assertRaises(RuntimeError):
                self.client.post(
                    f"/api/v1/organization/approval-tasks/{task['id']}/approve",
                    headers=self._headers(self.approver_uid),
                )
        finally:
            workflow_service._record_audit = orig_record_audit

        with Session(self.engine) as db:
            after_count = db.scalar(select(func.count()).select_from(Notification))
            self.assertEqual(after_count, before_count)
            self.assertEqual(
                db.scalar(
                    select(func.count()).select_from(Notification).where(
                        Notification.request_id == UUID(req["id"]),
                        Notification.event_type == "REQUEST_APPROVED",
                    )
                ),
                0,
            )


if __name__ == "__main__":
    unittest.main()
