"""Business-request lifecycle API tests using isolated SQLite databases."""

from __future__ import annotations

import unittest
import json
import time
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.rate_limit import limiter
from app.database.base import Base
from app.database.connection import get_db
from app.main import app
from app.modules.organizations.models import (
    AuditEvent,
    Department,
    DepartmentMembership,
    Organization,
    OrganizationMembership,
)
from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.platform_admin.models import PlatformAdministrator
from app.modules.requests.models import BusinessRequest, RequestStatusHistory
from app.modules.requests.models import RequestComment


class RequestLifecycleAPITests(unittest.TestCase):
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
        self.owner = self.create_user("lifecycle-owner@example.com")
        response = self.client.post(
            "/api/v1/organizations",
            json={"name": "Lifecycle Co", "company_email": "lifecycle@example.com"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.organization_id = UUID(response.json()["id"])
        with Session(self.engine) as db:
            organization = db.get(Organization, self.organization_id)
            organization.status = "active"
            organization.is_active = True
            db.commit()
        self.template_id, self.version_id = self.create_published_template()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self.previous_overrides)
        self.engine.dispose()

    def create_user(self, email: str) -> dict[str, str]:
        response = self.client.post(
            "/api/v1/auth/register",
            json={"name": email.split("@")[0], "email": email, "password": "lifecycle-secure-test-password"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        user_id = response.json()["id"]
        response = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "lifecycle-secure-test-password"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return {"id": user_id, "token": response.json()["access_token"]}

    def auth(self, user: dict[str, str], organization_id: UUID | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {user['token']}"}
        org_id = organization_id or getattr(self, "organization_id", None)
        if org_id:
            headers["X-Organization-ID"] = str(org_id)
        return headers

    def create_published_template(self) -> tuple[UUID, UUID]:
        response = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": "expense", "name": "Expense"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        type_id = response.json()["id"]
        self.request_type_id = UUID(type_id)
        response = self.client.post(
            f"/api/v1/organization/request-types/{type_id}/templates",
            json={"request_type_id": type_id, "slug": "expense-request", "name": "Expense Request"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        template_id = response.json()["id"]
        form = {
            "fields": [
                {"id": "purpose", "label": "Purpose", "type": "text", "required": True, "max_length": 100},
                {"id": "amount", "label": "Amount", "type": "number", "required": True, "minimum": 0},
            ]
        }
        response = self.client.post(
            f"/api/v1/organization/request-templates/{template_id}/versions",
            json={"form_definition": form},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        version_id = response.json()["id"]
        response = self.client.post(
            f"/api/v1/organization/request-templates/{template_id}/versions/{version_id}/publish",
            json={},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 200, response.text)
        return UUID(template_id), UUID(version_id)

    def create_draft(self, **overrides) -> dict:
        payload = {
            "template_version_id": str(self.version_id),
            "title": "Laptop purchase",
            "form_data": {"purpose": "Development work", "amount": 1200},
        }
        payload.update(overrides)
        response = self.client.post(
            "/api/v1/organization/requests", json=payload, headers=self.auth(self.owner)
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def create_member_with_permissions(
        self, email: str, permission_codes: list[str], *, department_id: UUID | None = None
    ) -> dict[str, str]:
        member_user = self.create_user(email)
        with Session(self.engine) as db:
            membership = OrganizationMembership(
                organization_id=self.organization_id,
                user_id=UUID(member_user["id"]),
                status="active",
            )
            role = Role(
                organization_id=self.organization_id,
                name=f"test-role-{email.split('@')[0]}",
                is_system=False,
            )
            if permission_codes:
                role.permissions = list(
                    db.scalars(select(Permission).where(Permission.code.in_(permission_codes))).all()
                )
                self.assertEqual({permission.code for permission in role.permissions}, set(permission_codes))
            db.add_all([membership, role])
            db.flush()
            db.add(MembershipRole(
                organization_id=self.organization_id,
                membership_id=membership.id,
                role_id=role.id,
            ))
            if department_id is not None:
                db.add(DepartmentMembership(
                    organization_id=self.organization_id,
                    membership_id=membership.id,
                    department_id=department_id,
                ))
            db.commit()
        return member_user

    def assign_request_department(self, request_id: str, department_id: UUID) -> None:
        with Session(self.engine) as db:
            request = db.get(BusinessRequest, UUID(request_id))
            request.department_id = department_id
            db.commit()

    def test_create_pins_exact_version_and_uses_membership_from_context(self) -> None:
        result = self.create_draft()
        self.assertEqual(result["status"], "DRAFT")
        self.assertEqual(result["template_id"], str(self.template_id))
        self.assertEqual(result["template_version_id"], str(self.version_id))
        with Session(self.engine) as db:
            row = db.get(BusinessRequest, UUID(result["id"]))
            self.assertNotEqual(row.requester_membership_id, UUID(self.owner["id"]))

    def test_idempotent_create_replays_same_request_without_duplicate(self) -> None:
        key = "idempotency-key-for-request-001"
        first = self.client.post(
            "/api/v1/organization/requests",
            json={
                "template_version_id": str(self.version_id),
                "title": "Laptop purchase",
                "form_data": {"purpose": "Development work", "amount": 1200},
                "idempotency_key": key,
            },
            headers=self.auth(self.owner),
        )
        self.assertEqual(first.status_code, 201, first.text)
        second = self.client.post(
            "/api/v1/organization/requests",
            json={
                "template_version_id": str(self.version_id),
                "title": "Laptop purchase",
                "form_data": {"purpose": "Development work", "amount": 1200},
                "idempotency_key": key,
            },
            headers=self.auth(self.owner),
        )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["id"], first.json()["id"])
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(BusinessRequest)), 1)
            stored = db.scalar(select(BusinessRequest))
            self.assertEqual(len(stored.submission_key_hash), 64)
            self.assertNotEqual(stored.submission_key_hash, key)

    def test_invalid_data_and_inactive_or_unpublished_template_are_rejected(self) -> None:
        invalid = self.client.post(
            "/api/v1/organization/requests",
            json={"template_version_id": str(self.version_id), "title": "Bad", "form_data": {"purpose": "missing amount", "unknown": 5}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(invalid.status_code, 422)
        wrong_tenant = self.client.post(
            "/api/v1/organization/requests",
            json={"template_version_id": str(UUID(int=0)), "title": "Bad", "form_data": {}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(wrong_tenant.status_code, 404)

    def test_owner_can_update_draft_but_not_after_submission(self) -> None:
        request = self.create_draft()
        updated = self.client.patch(
            f"/api/v1/organization/requests/{request['id']}",
            json={"title": "Updated purchase", "form_data": {"purpose": "Office setup", "amount": 950}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["title"], "Updated purchase")
        invalid = self.client.patch(
            f"/api/v1/organization/requests/{request['id']}",
            json={"form_data": {"purpose": "still required", "unexpected": True}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(invalid.status_code, 422)
        submitted = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/submit", headers=self.auth(self.owner)
        )
        self.assertEqual(submitted.status_code, 200, submitted.text)
        immutable = self.client.patch(
            f"/api/v1/organization/requests/{request['id']}", json={"title": "Too late"}, headers=self.auth(self.owner)
        )
        self.assertEqual(immutable.status_code, 409)

    def test_submit_revalidates_and_records_initial_transition_atomically(self) -> None:
        request = self.create_draft()
        response = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/submit", headers=self.auth(self.owner)
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "SUBMITTED")
        self.assertIsNotNone(response.json()["submitted_at"])
        history = self.client.get(
            f"/api/v1/organization/requests/{request['id']}/history", headers=self.auth(self.owner)
        )
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(len(history.json()), 1)
        self.assertEqual(history.json()[0]["sequence_number"], 1)
        self.assertEqual(history.json()[0]["from_status"], "DRAFT")
        self.assertEqual(history.json()[0]["to_status"], "SUBMITTED")
        repeated = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/submit", headers=self.auth(self.owner)
        )
        self.assertEqual(repeated.status_code, 409)
        self.assertEqual(len(self.client.get(f"/api/v1/organization/requests/{request['id']}/history", headers=self.auth(self.owner)).json()), 1)

    def test_submit_revalidates_stored_data_and_rolls_back_without_history(self) -> None:
        request = self.create_draft()
        with Session(self.engine) as db:
            stored = db.get(BusinessRequest, UUID(request["id"]))
            stored.form_data = {"purpose": "missing required amount"}
            db.commit()
        response = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/submit", headers=self.auth(self.owner)
        )
        self.assertEqual(response.status_code, 422)
        with Session(self.engine) as db:
            self.assertEqual(db.get(BusinessRequest, UUID(request["id"])).status, "DRAFT")
            self.assertEqual(
                db.scalar(
                    select(func.count()).select_from(RequestStatusHistory).where(
                        RequestStatusHistory.request_id == UUID(request["id"])
                    )
                ),
                0,
            )

    def test_withdrawal_cancellation_and_terminal_transitions(self) -> None:
        submitted = self.create_draft()
        self.client.post(f"/api/v1/organization/requests/{submitted['id']}/submit", headers=self.auth(self.owner))
        withdrawn = self.client.post(f"/api/v1/organization/requests/{submitted['id']}/withdraw", headers=self.auth(self.owner))
        self.assertEqual(withdrawn.status_code, 200, withdrawn.text)
        self.assertEqual(withdrawn.json()["status"], "WITHDRAWN")
        self.assertIsNotNone(withdrawn.json()["closed_at"])
        self.assertEqual(self.client.post(f"/api/v1/organization/requests/{submitted['id']}/withdraw", headers=self.auth(self.owner)).status_code, 409)

        draft = self.create_draft(title="Cancel this draft")
        cancelled = self.client.post(f"/api/v1/organization/requests/{draft['id']}/cancel", headers=self.auth(self.owner))
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["status"], "CANCELLED")
        self.assertEqual(self.client.post(f"/api/v1/organization/requests/{draft['id']}/submit", headers=self.auth(self.owner)).status_code, 409)

    def test_history_is_chronological_and_request_visibility_is_owner_only(self) -> None:
        request = self.create_draft()
        self.client.post(f"/api/v1/organization/requests/{request['id']}/submit", headers=self.auth(self.owner))
        self.client.post(f"/api/v1/organization/requests/{request['id']}/withdraw", headers=self.auth(self.owner))
        history = self.client.get(f"/api/v1/organization/requests/{request['id']}/history", headers=self.auth(self.owner))
        self.assertEqual([row["sequence_number"] for row in history.json()], [1, 2])
        self.assertEqual([row["to_status"] for row in history.json()], ["SUBMITTED", "WITHDRAWN"])

        worker = self.create_user("lifecycle-worker@example.com")
        with Session(self.engine) as db:
            db.add(OrganizationMembership(organization_id=self.organization_id, user_id=UUID(worker["id"]), status="active"))
            db.commit()
        detail = self.client.get(f"/api/v1/organization/requests/{request['id']}", headers=self.auth(worker))
        self.assertEqual(detail.status_code, 404)
        self.assertEqual(self.client.get("/api/v1/organization/requests", headers=self.auth(worker)).json()["total"], 0)
        self.assertEqual(self.client.get(f"/api/v1/organization/requests/{request['id']}/history", headers=self.auth(worker)).status_code, 404)

        # Even a user who belongs to a second tenant cannot use that tenant's
        # context to retrieve a request owned in the first tenant.
        other_org_id = UUID("8fb31448-bf71-4516-8527-169f488e9319")
        with Session(self.engine) as db:
            db.add(Organization(
                id=other_org_id, name="Second Tenant", slug="second-tenant-lifecycle",
                status="active", is_active=True,
            ))
            db.flush()
            db.add(OrganizationMembership(
                organization_id=other_org_id, user_id=UUID(self.owner["id"]), status="active"
            ))
            db.commit()
        cross_tenant = self.client.get(
            f"/api/v1/organization/requests/{request['id']}",
            headers=self.auth(self.owner, other_org_id),
        )
        self.assertEqual(cross_tenant.status_code, 404)

    def test_request_listing_is_paginated_and_omits_form_answers(self) -> None:
        self.create_draft(title="First request")
        self.create_draft(title="Second request")
        response = self.client.get(
            "/api/v1/organization/requests?page=1&page_size=1", headers=self.auth(self.owner)
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["total"], 2)
        self.assertEqual(response.json()["page_size"], 1)
        self.assertEqual(len(response.json()["items"]), 1)
        self.assertNotIn("form_data", response.json()["items"][0])

    def test_cancel_requires_explicit_permission_and_request_visibility(self) -> None:
        request = self.create_draft()
        worker = self.create_member_with_permissions(
            "lifecycle-cancel-worker@example.com", ["requests.cancel"]
        )
        denied = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/cancel", headers=self.auth(worker)
        )
        self.assertEqual(denied.status_code, 404)
        cancelled = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/cancel", headers=self.auth(self.owner)
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["status"], "CANCELLED")
        with Session(self.engine) as db:
            rows = db.scalars(select(RequestStatusHistory).where(RequestStatusHistory.request_id == UUID(request["id"]))).all()
            self.assertEqual(len(rows), 1)

    def test_department_permission_requires_active_assignment_across_list_detail_history(self) -> None:
        department_id = UUID("415f8224-4a65-4354-a8ca-15250f367371")
        with Session(self.engine) as db:
            db.add(Department(
                id=department_id,
                organization_id=self.organization_id,
                name="Finance Request Department",
                is_active=True,
            ))
            db.commit()
        request = self.create_draft()
        self.assign_request_department(request["id"], department_id)
        self.client.post(
            f"/api/v1/organization/requests/{request['id']}/submit", headers=self.auth(self.owner)
        )
        manager = self.create_member_with_permissions(
            "lifecycle-dept-manager@example.com",
            ["requests.read.department"],
            department_id=department_id,
        )
        self.assertEqual(
            self.client.get("/api/v1/organization/requests", headers=self.auth(manager)).json()["total"], 1
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/organization/requests/{request['id']}", headers=self.auth(manager)
            ).status_code,
            200,
        )
        self.assertEqual(
            len(self.client.get(
                f"/api/v1/organization/requests/{request['id']}/history", headers=self.auth(manager)
            ).json()),
            1,
        )

        unassigned_manager = self.create_member_with_permissions(
            "lifecycle-unassigned-manager@example.com", ["requests.read.department"]
        )
        self.assertEqual(
            self.client.get("/api/v1/organization/requests", headers=self.auth(unassigned_manager)).json()["total"], 0
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/organization/requests/{request['id']}", headers=self.auth(unassigned_manager)
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/organization/requests/{request['id']}/history",
                headers=self.auth(unassigned_manager),
            ).status_code,
            404,
        )

        no_read_permission = self.create_member_with_permissions(
            "lifecycle-no-read-manager@example.com",
            [],
            department_id=department_id,
        )
        self.assertEqual(
            self.client.get("/api/v1/organization/requests", headers=self.auth(no_read_permission)).json()["total"], 0
        )
        with Session(self.engine) as db:
            manager_membership_id = db.scalar(
                select(OrganizationMembership.id).where(
                    OrganizationMembership.organization_id == self.organization_id,
                    OrganizationMembership.user_id == UUID(manager["id"]),
                )
            )
            db.execute(
                delete(DepartmentMembership).where(
                    DepartmentMembership.organization_id == self.organization_id,
                    DepartmentMembership.membership_id == manager_membership_id,
                )
            )
            db.commit()
        self.assertEqual(
            self.client.get("/api/v1/organization/requests", headers=self.auth(manager)).json()["total"], 0
        )
        with Session(self.engine) as db:
            db.add(DepartmentMembership(
                organization_id=self.organization_id,
                membership_id=manager_membership_id,
                department_id=department_id,
            ))
            db.get(Department, department_id).is_active = False
            db.commit()
        self.assertEqual(
            self.client.get("/api/v1/organization/requests", headers=self.auth(manager)).json()["total"], 0
        )

    def test_explicit_organization_wide_permission_grants_visibility(self) -> None:
        request = self.create_draft()
        reader = self.create_member_with_permissions(
            "lifecycle-org-reader@example.com", ["requests.read.all"]
        )
        self.assertEqual(
            self.client.get("/api/v1/organization/requests", headers=self.auth(reader)).json()["total"], 1
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/organization/requests/{request['id']}", headers=self.auth(reader)
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/organization/requests/{request['id']}/history", headers=self.auth(reader)
            ).status_code,
            200,
        )

    def test_inactive_membership_and_organization_are_denied(self) -> None:
        request = self.create_draft()
        with Session(self.engine) as db:
            membership = db.scalar(
                select(OrganizationMembership).where(
                    OrganizationMembership.organization_id == self.organization_id,
                    OrganizationMembership.user_id == UUID(self.owner["id"]),
                )
            )
            membership.status = "inactive"
            db.commit()
        inactive_member = self.client.get(
            f"/api/v1/organization/requests/{request['id']}", headers=self.auth(self.owner)
        )
        self.assertEqual(inactive_member.status_code, 404)
        with Session(self.engine) as db:
            db.scalar(select(OrganizationMembership).where(
                OrganizationMembership.organization_id == self.organization_id,
                OrganizationMembership.user_id == UUID(self.owner["id"]),
            )).status = "active"
            db.get(Organization, self.organization_id).is_active = False
            db.get(Organization, self.organization_id).status = "suspended"
            db.commit()
        inactive_org = self.client.get(
            "/api/v1/organization/requests", headers=self.auth(self.owner)
        )
        self.assertEqual(inactive_org.status_code, 403)

    def test_platform_administrator_without_membership_gets_no_tenant_access(self) -> None:
        platform_user = self.create_user("platform-only-request-user@example.com")
        with Session(self.engine) as db:
            db.add(PlatformAdministrator(user_id=UUID(platform_user["id"]), is_active=True))
            db.commit()
        response = self.client.get(
            "/api/v1/organization/requests",
            headers=self.auth(platform_user, self.organization_id),
        )
        self.assertEqual(response.status_code, 404)

    def test_requester_can_create_and_retrieve_comments_with_safe_audit(self) -> None:
        request = self.create_draft()
        body = "Contains confidential budget details."
        created = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/comments",
            json={"body": body},
            headers=self.auth(self.owner),
        )
        self.assertEqual(created.status_code, 201, created.text)
        comment = created.json()
        self.assertEqual(comment["body"], body)
        self.assertEqual(comment["request_id"], request["id"])
        with Session(self.engine) as db:
            membership_id = db.scalar(
                select(OrganizationMembership.id).where(
                    OrganizationMembership.organization_id == self.organization_id,
                    OrganizationMembership.user_id == UUID(self.owner["id"]),
                )
            )
            self.assertEqual(comment["author_membership_id"], str(membership_id))
            event = db.scalar(
                select(AuditEvent).where(
                    AuditEvent.entity_type == "request_comment",
                    AuditEvent.entity_id == comment["id"],
                )
            )
            self.assertIsNotNone(event)
            metadata = json.loads(event.metadata_json)
            self.assertEqual(metadata, {"request_id": request["id"]})
            self.assertNotIn(body, event.metadata_json)

        listed = self.client.get(
            f"/api/v1/organization/requests/{request['id']}/comments",
            headers=self.auth(self.owner),
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["total"], 1)
        self.assertEqual(listed.json()["items"][0]["id"], comment["id"])

    def test_comments_are_chronological_and_paginated(self) -> None:
        request = self.create_draft()
        comment_ids = []
        for body in ("first", "second", "third"):
            created = self.client.post(
                f"/api/v1/organization/requests/{request['id']}/comments",
                json={"body": body},
                headers=self.auth(self.owner),
            )
            self.assertEqual(created.status_code, 201, created.text)
            comment_ids.append(created.json()["id"])
            time.sleep(0.002)
        first_page = self.client.get(
            f"/api/v1/organization/requests/{request['id']}/comments?page=1&page_size=2",
            headers=self.auth(self.owner),
        )
        second_page = self.client.get(
            f"/api/v1/organization/requests/{request['id']}/comments?page=2&page_size=2",
            headers=self.auth(self.owner),
        )
        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(first_page.json()["total"], 3)
        self.assertEqual([row["body"] for row in first_page.json()["items"]], ["first", "second"])
        self.assertEqual([row["body"] for row in second_page.json()["items"]], ["third"])
        self.assertEqual(
            [row["id"] for row in first_page.json()["items"]] + [row["id"] for row in second_page.json()["items"]],
            comment_ids,
        )

    def test_department_comment_access_needs_read_comment_permissions_and_assignment(self) -> None:
        department_id = UUID("b9717b5a-61e9-4fca-a29d-4ccb72a8e6b1")
        with Session(self.engine) as db:
            db.add(Department(
                id=department_id,
                organization_id=self.organization_id,
                name="Comments Department",
                is_active=True,
            ))
            db.commit()
        request = self.create_draft()
        self.assign_request_department(request["id"], department_id)
        manager = self.create_member_with_permissions(
            "comment-department-manager@example.com",
            ["requests.read.department", "requests.comment.department"],
            department_id=department_id,
        )
        created = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/comments",
            json={"body": "Department review note"},
            headers=self.auth(manager),
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(
            self.client.get(
                f"/api/v1/organization/requests/{request['id']}/comments",
                headers=self.auth(manager),
            ).status_code,
            200,
        )
        with Session(self.engine) as db:
            manager_membership = db.scalar(
                select(OrganizationMembership).where(
                    OrganizationMembership.user_id == UUID(manager["id"]),
                    OrganizationMembership.organization_id == self.organization_id,
                )
            )
            db.delete(manager_membership.department_assignments[0])
            db.commit()
        self.assertEqual(
            self.client.get(
                f"/api/v1/organization/requests/{request['id']}/comments",
                headers=self.auth(manager),
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/organization/requests/{request['id']}/comments",
                json={"body": "Should be hidden"},
                headers=self.auth(manager),
            ).status_code,
            404,
        )

    def test_organization_comment_access_requires_explicit_read_and_comment_permissions(self) -> None:
        request = self.create_draft()
        read_only = self.create_member_with_permissions(
            "comment-read-only@example.com", ["requests.read.all"]
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/organization/requests/{request['id']}/comments",
                headers=self.auth(read_only),
            ).status_code,
            200,
        )
        denied = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/comments",
            json={"body": "No comment permission"},
            headers=self.auth(read_only),
        )
        self.assertEqual(denied.status_code, 403)
        writer = self.create_member_with_permissions(
            "comment-org-writer@example.com", ["requests.read.all", "requests.comment.all"]
        )
        created = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/comments",
            json={"body": "Organization comment"},
            headers=self.auth(writer),
        )
        self.assertEqual(created.status_code, 201, created.text)

    def test_comment_visibility_denies_other_members_cross_tenant_and_inactive_members(self) -> None:
        request = self.create_draft()
        other_member = self.create_user("comment-other-member@example.com")
        with Session(self.engine) as db:
            membership = OrganizationMembership(
                organization_id=self.organization_id,
                user_id=UUID(other_member["id"]),
                status="active",
            )
            db.add(membership)
            db.commit()
        path = f"/api/v1/organization/requests/{request['id']}/comments"
        self.assertEqual(self.client.get(path, headers=self.auth(other_member)).status_code, 404)
        self.assertEqual(
            self.client.post(path, json={"body": "hidden"}, headers=self.auth(other_member)).status_code,
            404,
        )
        with Session(self.engine) as db:
            membership = db.scalar(
                select(OrganizationMembership).where(
                    OrganizationMembership.organization_id == self.organization_id,
                    OrganizationMembership.user_id == UUID(other_member["id"]),
                )
            )
            membership.status = "inactive"
            db.commit()
        self.assertEqual(self.client.get(path, headers=self.auth(other_member)).status_code, 404)

        other_org_id = UUID("60f821d7-aa4d-4d59-a0aa-e634efec7a9f")
        with Session(self.engine) as db:
            db.add(Organization(
                id=other_org_id,
                name="Comment Tenant",
                slug="comment-tenant",
                status="active",
                is_active=True,
            ))
            db.flush()
            db.add(OrganizationMembership(
                organization_id=other_org_id,
                user_id=UUID(self.owner["id"]),
                status="active",
            ))
            db.commit()
        self.assertEqual(
            self.client.get(path, headers=self.auth(self.owner, other_org_id)).status_code,
            404,
        )

    def test_terminal_requests_allow_reading_existing_comments_but_not_new_comments(self) -> None:
        request = self.create_draft()
        created = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/comments",
            json={"body": "Before close"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(created.status_code, 201)
        self.client.post(
            f"/api/v1/organization/requests/{request['id']}/submit", headers=self.auth(self.owner)
        )
        self.client.post(
            f"/api/v1/organization/requests/{request['id']}/withdraw", headers=self.auth(self.owner)
        )
        listing = self.client.get(
            f"/api/v1/organization/requests/{request['id']}/comments",
            headers=self.auth(self.owner),
        )
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["total"], 1)
        denied = self.client.post(
            f"/api/v1/organization/requests/{request['id']}/comments",
            json={"body": "After close"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(denied.status_code, 409)

    def test_comment_body_limits_and_server_fields_are_enforced(self) -> None:
        request = self.create_draft()
        path = f"/api/v1/organization/requests/{request['id']}/comments"
        for payload in (
            {"body": "   "},
            {"body": "x" * 10001},
            {"body": "valid", "organization_id": str(self.organization_id)},
            {"body": "valid", "author_membership_id": str(UUID(self.owner["id"]))},
        ):
            with self.subTest(payload_keys=payload.keys()):
                response = self.client.post(path, json=payload, headers=self.auth(self.owner))
                self.assertEqual(response.status_code, 422)

    def test_audit_records_only_status_metadata(self) -> None:
        request = self.create_draft()
        self.client.post(f"/api/v1/organization/requests/{request['id']}/submit", headers=self.auth(self.owner))
        with Session(self.engine) as db:
            events = db.scalars(
                select(AuditEvent).where(
                    AuditEvent.organization_id == self.organization_id,
                    AuditEvent.entity_type == "business_request",
                )
            ).all()
            self.assertTrue(events)
            for item in events:
                metadata = json.loads(item.metadata_json)
                self.assertLessEqual(set(metadata), {"status"})
                self.assertNotIn("Development work", item.metadata_json)

    def test_employee_form_catalog_shows_only_active_published_forms_without_manage_permission(self) -> None:
        worker = self.create_member_with_permissions("catalog-worker@example.com", [])
        response = self.client.get(
            "/api/v1/organization/request-catalog/types", headers=self.auth(worker)
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item["id"] for item in response.json()], [str(self.request_type_id)])
        self.assertNotIn("organization_id", response.json()[0])
        self.assertNotIn("created_at", response.json()[0])

        empty_type = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": "active-empty", "name": "Active Without Forms"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(empty_type.status_code, 201, empty_type.text)
        inactive_type = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": "inactive-type", "name": "Inactive Type"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(inactive_type.status_code, 201, inactive_type.text)
        self.client.patch(
            f"/api/v1/organization/request-types/{inactive_type.json()['id']}",
            json={"is_active": False},
            headers=self.auth(self.owner),
        )
        response = self.client.get(
            "/api/v1/organization/request-catalog/types", headers=self.auth(worker)
        )
        self.assertEqual(
            {item["id"] for item in response.json()},
            {str(self.request_type_id), empty_type.json()["id"]},
        )

        # Drafts are excluded even if the caller knows the template identifier.
        draft = self.client.post(
            f"/api/v1/organization/request-templates/{self.template_id}/versions",
            json={"form_definition": {"fields": [{"id": "extra", "label": "Extra", "type": "text"}]}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(draft.status_code, 201, draft.text)
        inactive_template = self.client.post(
            f"/api/v1/organization/request-types/{self.request_type_id}/templates",
            json={"request_type_id": str(self.request_type_id), "slug": "inactive-template", "name": "Inactive Template"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(inactive_template.status_code, 201, inactive_template.text)
        inactive_template_id = inactive_template.json()["id"]
        inactive_version = self.client.post(
            f"/api/v1/organization/request-templates/{inactive_template_id}/versions",
            json={"form_definition": {"fields": [{"id": "detail", "label": "Detail", "type": "text"}]}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(inactive_version.status_code, 201, inactive_version.text)
        self.client.post(
            f"/api/v1/organization/request-templates/{inactive_template_id}/versions/{inactive_version.json()['id']}/publish",
            json={},
            headers=self.auth(self.owner),
        )
        deactivated = self.client.patch(
            f"/api/v1/organization/request-templates/{inactive_template_id}",
            json={"is_active": False},
            headers=self.auth(self.owner),
        )
        self.assertEqual(deactivated.status_code, 200, deactivated.text)
        templates = self.client.get(
            "/api/v1/organization/request-catalog/templates", headers=self.auth(worker)
        )
        self.assertEqual(templates.status_code, 200, templates.text)
        self.assertEqual([item["id"] for item in templates.json()], [str(self.template_id)])
        versions = self.client.get(
            f"/api/v1/organization/request-catalog/templates/{self.template_id}/versions",
            headers=self.auth(worker),
        )
        self.assertEqual(versions.status_code, 200, versions.text)
        self.assertEqual([item["id"] for item in versions.json()], [str(self.version_id)])
        self.assertEqual(versions.json()[0]["form_definition"]["fields"][0]["id"], "purpose")
        self.assertNotIn("created_by_membership_id", versions.json()[0])

    def test_employee_form_catalog_is_tenant_scoped_and_requires_membership(self) -> None:
        other_org_id = UUID("e99a4c4b-0c47-4a7c-91be-24f6dec3df88")
        with Session(self.engine) as db:
            db.add(Organization(
                id=other_org_id, name="Catalog Tenant Two", slug="catalog-tenant-two",
                status="active", is_active=True,
            ))
            db.flush()
            db.add(OrganizationMembership(
                organization_id=other_org_id,
                user_id=UUID(self.owner["id"]),
                status="active",
            ))
            db.commit()
        denied = self.client.get(
            f"/api/v1/organization/request-catalog/templates/{self.template_id}/versions",
            headers=self.auth(self.owner, other_org_id),
        )
        self.assertEqual(denied.status_code, 404)
        isolated = self.client.get(
            "/api/v1/organization/request-catalog/types",
            headers=self.auth(self.owner, other_org_id),
        )
        self.assertEqual(isolated.status_code, 200, isolated.text)
        self.assertEqual(isolated.json(), [])


if __name__ == "__main__":
    unittest.main()
