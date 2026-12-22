"""Request type and template API tests using isolated SQLite persistence."""

from __future__ import annotations

import unittest
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register all shared metadata
from app.core.rate_limit import limiter
from app.database.base import Base
from app.database.connection import get_db
from app.main import app
from app.modules.organizations.models import AuditEvent, Organization, OrganizationMembership
from app.modules.requests.models import RequestTemplateVersion, RequestType


class RequestManagementAPITests(unittest.TestCase):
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
        self.owner = self.create_user("request-stage2-owner@example.com")
        response = self.client.post(
            "/api/v1/organizations",
            json={"name": "Request Stage Two Co", "company_email": "request-stage2@example.com"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.organization_id = UUID(response.json()["id"])
        with Session(self.engine) as db:
            organization = db.get(Organization, self.organization_id)
            organization.status = "active"
            organization.is_active = True
            db.commit()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self.previous_overrides)
        self.engine.dispose()

    def create_user(self, email: str) -> dict[str, str]:
        response = self.client.post(
            "/api/v1/auth/register",
            json={"name": email.split("@")[0], "email": email, "password": "request-stage2-secure-password"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        user_id = response.json()["id"]
        response = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "request-stage2-secure-password"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return {"id": user_id, "token": response.json()["access_token"]}

    def auth(self, user: dict[str, str], organization_id: UUID | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {user['token']}"}
        target_org = organization_id or getattr(self, "organization_id", None)
        if target_org:
            headers["X-Organization-ID"] = str(target_org)
        return headers

    @staticmethod
    def valid_form() -> dict:
        return {
            "fields": [
                {"id": "purpose", "label": "Purpose", "type": "text", "required": True},
                {"id": "amount", "label": "Amount", "type": "number", "minimum": 0},
            ]
        }

    def create_type_and_template(self) -> tuple[dict, dict]:
        response = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": "travel", "name": "Travel"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        request_type = response.json()
        response = self.client.post(
            f"/api/v1/organization/request-types/{request_type['id']}/templates",
            json={"request_type_id": request_type["id"], "slug": "travel-request", "name": "Travel Request"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        return request_type, response.json()

    def test_request_type_crud_deactivation_and_duplicate_handling(self) -> None:
        created = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": "TRAVEL", "name": "Travel"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()["code"], "travel")
        duplicate = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": "travel", "name": "Duplicate"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        listed = self.client.get("/api/v1/organization/request-types", headers=self.auth(self.owner))
        self.assertEqual([row["id"] for row in listed.json()], [created.json()["id"]])
        updated = self.client.patch(
            f"/api/v1/organization/request-types/{created.json()['id']}",
            json={"name": "Business Travel", "is_active": False},
            headers=self.auth(self.owner),
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertFalse(updated.json()["is_active"])

    def test_template_create_and_foreign_tenant_type_is_hidden(self) -> None:
        request_type, _ = self.create_type_and_template()
        other_org_id = UUID("a8c92114-d2b1-4fde-8f95-1845a663e988")
        foreign_type_id = UUID("5038c89c-0a1c-49fc-b4ef-57d0af49fbe7")
        with Session(self.engine) as db:
            other_org = Organization(
                id=other_org_id,
                name="Other Tenant",
                slug="other-tenant-requests",
                status="active",
                is_active=True,
            )
            db.add(other_org)
            db.flush()
            db.add(RequestType(id=foreign_type_id, organization_id=other_org_id, code="foreign", name="Foreign"))
            db.commit()
        response = self.client.post(
            f"/api/v1/organization/request-types/{foreign_type_id}/templates",
            json={"request_type_id": str(foreign_type_id), "slug": "foreign-template", "name": "Foreign"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "Request type not found.")
        self.assertEqual(request_type["organization_id"], str(self.organization_id))

    def test_permission_required_and_missing_context_rejected(self) -> None:
        worker = self.create_user("request-stage2-worker@example.com")
        with Session(self.engine) as db:
            db.add(OrganizationMembership(organization_id=self.organization_id, user_id=UUID(worker["id"]), status="active"))
            db.commit()
        denied = self.client.get("/api/v1/organization/request-types", headers=self.auth(worker))
        self.assertEqual(denied.status_code, 403)
        missing_context = self.client.get(
            "/api/v1/organization/request-types",
            headers={"Authorization": f"Bearer {self.owner['token']}"},
        )
        self.assertEqual(missing_context.status_code, 422)

    def test_draft_edit_publish_and_published_immutability(self) -> None:
        _, template = self.create_type_and_template()
        draft_response = self.client.post(
            f"/api/v1/organization/request-templates/{template['id']}/versions",
            json={"form_definition": self.valid_form(), "ui_schema": {"layout": "vertical"}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(draft_response.status_code, 201, draft_response.text)
        draft = draft_response.json()
        self.assertEqual(draft["status"], "DRAFT")
        updated = self.client.patch(
            f"/api/v1/organization/request-templates/{template['id']}/versions/{draft['id']}",
            json={"form_definition": self.valid_form(), "ui_schema": {"layout": "compact"}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        published = self.client.post(
            f"/api/v1/organization/request-templates/{template['id']}/versions/{draft['id']}/publish",
            json={},
            headers=self.auth(self.owner),
        )
        self.assertEqual(published.status_code, 200, published.text)
        self.assertEqual(published.json()["status"], "PUBLISHED")
        self.assertIsNotNone(published.json()["published_at"])
        immutable = self.client.patch(
            f"/api/v1/organization/request-templates/{template['id']}/versions/{draft['id']}",
            json={"ui_schema": {"layout": "changed"}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(immutable.status_code, 409)
        republish = self.client.post(
            f"/api/v1/organization/request-templates/{template['id']}/versions/{draft['id']}/publish",
            json={},
            headers=self.auth(self.owner),
        )
        self.assertEqual(republish.status_code, 409)
        with Session(self.engine) as db:
            persisted = db.get(RequestTemplateVersion, UUID(draft["id"]))
            self.assertEqual(persisted.ui_schema, {"layout": "compact"})

    def test_invalid_draft_cannot_publish_and_audit_excludes_form_values(self) -> None:
        _, template = self.create_type_and_template()
        draft = self.client.post(
            f"/api/v1/organization/request-templates/{template['id']}/versions",
            json={"form_definition": {"fields": []}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(draft.status_code, 201, draft.text)
        failed = self.client.post(
            f"/api/v1/organization/request-templates/{template['id']}/versions/{draft.json()['id']}/publish",
            json={},
            headers=self.auth(self.owner),
        )
        self.assertEqual(failed.status_code, 422, failed.text)
        with Session(self.engine) as db:
            audit_rows = db.scalars(select(AuditEvent).where(AuditEvent.organization_id == self.organization_id)).all()
            self.assertTrue(audit_rows)
            self.assertTrue(all("fields" not in row.metadata_json for row in audit_rows))
            self.assertEqual(db.get(RequestTemplateVersion, UUID(draft.json()["id"])).status, "DRAFT")

    def test_request_type_approval_required_create_update_and_serialization(self) -> None:
        default_resp = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": "travel", "name": "Travel Request", "description": "Trips"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(default_resp.status_code, 201, default_resp.text)
        default_body = default_resp.json()
        self.assertFalse(default_body["approval_required"])

        true_resp = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": "leave", "name": "Leave Request", "approval_required": True},
            headers=self.auth(self.owner),
        )
        self.assertEqual(true_resp.status_code, 201, true_resp.text)
        self.assertTrue(true_resp.json()["approval_required"])

        false_resp = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": "supplies", "name": "Office Supplies", "approval_required": False},
            headers=self.auth(self.owner),
        )
        self.assertEqual(false_resp.status_code, 201, false_resp.text)
        self.assertFalse(false_resp.json()["approval_required"])

        enable_resp = self.client.patch(
            f"/api/v1/organization/request-types/{default_body['id']}",
            json={"approval_required": True},
            headers=self.auth(self.owner),
        )
        self.assertEqual(enable_resp.status_code, 200, enable_resp.text)
        enabled = enable_resp.json()
        self.assertTrue(enabled["approval_required"])
        self.assertEqual(enabled["code"], "travel")
        self.assertEqual(enabled["name"], "Travel Request")
        self.assertEqual(enabled["description"], "Trips")
        self.assertTrue(enabled["is_active"])

        disable_resp = self.client.patch(
            f"/api/v1/organization/request-types/{default_body['id']}",
            json={"approval_required": False},
            headers=self.auth(self.owner),
        )
        self.assertEqual(disable_resp.status_code, 200, disable_resp.text)
        disabled = disable_resp.json()
        self.assertFalse(disabled["approval_required"])
        self.assertEqual(disabled["code"], "travel")
        self.assertEqual(disabled["name"], "Travel Request")
        self.assertEqual(disabled["description"], "Trips")
        self.assertTrue(disabled["is_active"])

        null_resp = self.client.patch(
            f"/api/v1/organization/request-types/{default_body['id']}",
            json={"approval_required": None},
            headers=self.auth(self.owner),
        )
        self.assertEqual(null_resp.status_code, 422, null_resp.text)


if __name__ == "__main__":
    unittest.main()
