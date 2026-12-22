"""Offline tests for Phase 8 platform-admin organization management."""

from __future__ import annotations

import json
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.database.base import Base
from app.database.connection import get_db
from app.main import app
from app.modules.identity.models import User
from app.modules.identity.security import create_access_token, hash_password
from app.modules.organizations.models import AuditEvent, Organization
from app.modules.platform_admin.models import PlatformAdministrator


class PlatformOrganizationsTests(unittest.TestCase):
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
            self.platform_admin = self._create_user(db, "platform@workflowx.test", "Platform Admin")
            self.inactive_platform_admin = self._create_user(
                db, "inactive-platform@workflowx.test", "Inactive Platform Admin"
            )
            self.org_owner = self._create_user(db, "owner@acme.test", "Org Owner")
            self.regular_user = self._create_user(db, "regular@user.test", "Regular User")
            db.flush()

            db.add(PlatformAdministrator(user_id=self.platform_admin.id, is_active=True))
            db.add(PlatformAdministrator(user_id=self.inactive_platform_admin.id, is_active=False))
            db.commit()

            self.platform_headers = self._auth_headers(self.platform_admin.id)
            self.inactive_platform_headers = self._auth_headers(self.inactive_platform_admin.id)
            self.owner_headers = self._auth_headers(self.org_owner.id)
            self.regular_headers = self._auth_headers(self.regular_user.id)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.engine.dispose()

    def _create_user(self, db: Session, email: str, display_name: str) -> User:
        user = User(
            email=email,
            password_hash=hash_password("StrongPass123!"),
            display_name=display_name,
            is_active=True,
        )
        db.add(user)
        db.flush()
        return user

    @staticmethod
    def _auth_headers(user_id) -> dict[str, str]:
        token = create_access_token(user_id)
        return {"Authorization": f"Bearer {token}"}

    def _create_pending_org(self, name: str = "Acme Corp", email: str = "ops@acme.example.com") -> dict:
        resp = self.client.post(
            "/api/v1/organizations",
            headers=self.owner_headers,
            json={
                "name": name,
                "company_email": email,
            },
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()

    def test_list_organizations_with_pagination_and_status_filter(self) -> None:
        org_a = self._create_pending_org("Alpha Corp", "alpha@acme.example.com")
        org_b = self._create_pending_org("Beta Corp", "beta@acme.example.com")

        activate_resp = self.client.post(
            f"/api/v1/platform/organizations/{org_a['id']}/activate",
            headers=self.platform_headers,
        )
        self.assertEqual(activate_resp.status_code, 200, activate_resp.text)

        all_resp = self.client.get(
            "/api/v1/platform/organizations?page=1&page_size=1",
            headers=self.platform_headers,
        )
        self.assertEqual(all_resp.status_code, 200, all_resp.text)
        all_data = all_resp.json()
        self.assertEqual(all_data["total"], 2)
        self.assertEqual(all_data["page"], 1)
        self.assertEqual(all_data["page_size"], 1)
        self.assertEqual(len(all_data["items"]), 1)

        pending_resp = self.client.get(
            "/api/v1/platform/organizations?status=pending_verification",
            headers=self.platform_headers,
        )
        self.assertEqual(pending_resp.status_code, 200, pending_resp.text)
        pending_ids = [item["id"] for item in pending_resp.json()["items"]]
        self.assertEqual(pending_ids, [org_b["id"]])

        active_resp = self.client.get(
            "/api/v1/platform/organizations?status=active",
            headers=self.platform_headers,
        )
        self.assertEqual(active_resp.status_code, 200, active_resp.text)
        active_ids = [item["id"] for item in active_resp.json()["items"]]
        self.assertEqual(active_ids, [org_a["id"]])

    def test_platform_admin_activate_and_suspend_lifecycle_and_audit_events(self) -> None:
        org = self._create_pending_org()
        org_id = org["id"]
        self.assertEqual(org["status"], "pending_verification")
        self.assertFalse(org["is_active"])

        # Normal org operations are blocked while pending_verification
        pre_ops = self.client.get(
            "/api/v1/organization/notifications",
            headers={**self.owner_headers, "X-Organization-ID": org_id},
        )
        self.assertEqual(pre_ops.status_code, 403, pre_ops.text)

        # Platform admin activates the organization
        activate_resp = self.client.post(
            f"/api/v1/platform/organizations/{org_id}/activate",
            headers=self.platform_headers,
        )
        self.assertEqual(activate_resp.status_code, 200, activate_resp.text)
        activated = activate_resp.json()
        self.assertEqual(activated["status"], "active")
        self.assertTrue(activated["is_active"])

        # Normal org operations succeed after activation
        post_ops = self.client.get(
            "/api/v1/organization/notifications",
            headers={**self.owner_headers, "X-Organization-ID": org_id},
        )
        self.assertEqual(post_ops.status_code, 200, post_ops.text)
        self.assertEqual(post_ops.json()["total"], 0)

        # Platform admin suspends the active organization
        suspend_resp = self.client.post(
            f"/api/v1/platform/organizations/{org_id}/suspend",
            headers=self.platform_headers,
        )
        self.assertEqual(suspend_resp.status_code, 200, suspend_resp.text)
        suspended = suspend_resp.json()
        self.assertEqual(suspended["status"], "suspended")
        self.assertFalse(suspended["is_active"])

        # Normal org operations are blocked again while suspended
        suspended_ops = self.client.get(
            "/api/v1/organization/notifications",
            headers={**self.owner_headers, "X-Organization-ID": org_id},
        )
        self.assertEqual(suspended_ops.status_code, 403, suspended_ops.text)

        # Platform admin can reactivate a suspended organization
        reactivate_resp = self.client.post(
            f"/api/v1/platform/organizations/{org_id}/activate",
            headers=self.platform_headers,
        )
        self.assertEqual(reactivate_resp.status_code, 200, reactivate_resp.text)
        self.assertEqual(reactivate_resp.json()["status"], "active")
        self.assertTrue(reactivate_resp.json()["is_active"])

        # Verify audit events were recorded in the database
        with Session(self.engine) as db:
            events = db.scalars(
                select(AuditEvent)
                .where(
                    AuditEvent.entity_type == "organization",
                    AuditEvent.action.in_(
                        ["platform.organization.activated", "platform.organization.suspended"]
                    ),
                )
                .order_by(AuditEvent.created_at.asc())
            ).all()
            self.assertEqual(len(events), 3)
            self.assertEqual(events[0].action, "platform.organization.activated")
            self.assertEqual(events[0].actor_user_id, self.platform_admin.id)
            self.assertEqual(
                json.loads(events[0].metadata_json),
                {"status": "pending_verification->active"},
            )
            self.assertEqual(events[1].action, "platform.organization.suspended")
            self.assertEqual(
                json.loads(events[1].metadata_json),
                {"status": "active->suspended"},
            )
            self.assertEqual(events[2].action, "platform.organization.activated")
            self.assertEqual(
                json.loads(events[2].metadata_json),
                {"status": "suspended->active"},
            )

    def test_regular_user_and_org_owner_receive_403(self) -> None:
        org = self._create_pending_org()
        org_id = org["id"]

        for actor_headers in (
            self.regular_headers,
            self.owner_headers,
            self.inactive_platform_headers,
        ):
            list_resp = self.client.get(
                "/api/v1/platform/organizations",
                headers=actor_headers,
            )
            self.assertEqual(list_resp.status_code, 403, list_resp.text)

            act_resp = self.client.post(
                f"/api/v1/platform/organizations/{org_id}/activate",
                headers=actor_headers,
            )
            self.assertEqual(act_resp.status_code, 403, act_resp.text)

            susp_resp = self.client.post(
                f"/api/v1/platform/organizations/{org_id}/suspend",
                headers=actor_headers,
            )
            self.assertEqual(susp_resp.status_code, 403, susp_resp.text)

        # Unauthenticated requests are rejected
        unauth_resp = self.client.get("/api/v1/platform/organizations")
        self.assertEqual(unauth_resp.status_code, 401, unauth_resp.text)

    def test_invalid_state_transitions_return_409(self) -> None:
        org = self._create_pending_org()
        org_id = org["id"]

        # Cannot suspend pending_verification
        susp_pending = self.client.post(
            f"/api/v1/platform/organizations/{org_id}/suspend",
            headers=self.platform_headers,
        )
        self.assertEqual(susp_pending.status_code, 409, susp_pending.text)

        # Activate
        act_ok = self.client.post(
            f"/api/v1/platform/organizations/{org_id}/activate",
            headers=self.platform_headers,
        )
        self.assertEqual(act_ok.status_code, 200, act_ok.text)

        # Cannot activate already active
        act_again = self.client.post(
            f"/api/v1/platform/organizations/{org_id}/activate",
            headers=self.platform_headers,
        )
        self.assertEqual(act_again.status_code, 409, act_again.text)

        # Suspend
        susp_ok = self.client.post(
            f"/api/v1/platform/organizations/{org_id}/suspend",
            headers=self.platform_headers,
        )
        self.assertEqual(susp_ok.status_code, 200, susp_ok.text)

        # Cannot suspend already suspended
        susp_again = self.client.post(
            f"/api/v1/platform/organizations/{org_id}/suspend",
            headers=self.platform_headers,
        )
        self.assertEqual(susp_again.status_code, 409, susp_again.text)

    def test_nonexistent_organization_returns_404(self) -> None:
        missing_id = str(uuid4())

        act_resp = self.client.post(
            f"/api/v1/platform/organizations/{missing_id}/activate",
            headers=self.platform_headers,
        )
        self.assertEqual(act_resp.status_code, 404, act_resp.text)

        susp_resp = self.client.post(
            f"/api/v1/platform/organizations/{missing_id}/suspend",
            headers=self.platform_headers,
        )
        self.assertEqual(susp_resp.status_code, 404, susp_resp.text)


if __name__ == "__main__":
    unittest.main()
