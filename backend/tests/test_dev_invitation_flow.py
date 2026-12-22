"""Offline tests for local-dev-only invitation token exposure and self email verification."""

from __future__ import annotations

import hashlib
import unittest
from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import Settings, settings
from app.database.base import Base
from app.database.connection import get_db
from app.main import app
from app.modules.identity.models import User
from app.modules.identity.security import create_access_token, hash_password
from app.modules.organizations.models import Organization, OrganizationInvitation


class DevInvitationFlowTests(unittest.TestCase):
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
            self.owner = User(
                email="owner@example.com",
                password_hash=hash_password("StrongPass123!"),
                display_name="Org Owner",
                is_active=True,
                email_verified=True,
            )
            self.employee = User(
                email="employee@example.com",
                password_hash=hash_password("StrongPass123!"),
                display_name="Employee One",
                is_active=True,
                email_verified=False,
            )
            self.other_user = User(
                email="other@example.com",
                password_hash=hash_password("StrongPass123!"),
                display_name="Other User",
                is_active=True,
                email_verified=False,
            )
            db.add_all([self.owner, self.employee, self.other_user])
            db.commit()
            self.other_user_id = self.other_user.id

            self.owner_headers = {"Authorization": f"Bearer {create_access_token(self.owner.id)}"}
            self.employee_headers = {
                "Authorization": f"Bearer {create_access_token(self.employee.id)}"
            }

        org_resp = self.client.post(
            "/api/v1/organizations",
            headers=self.owner_headers,
            json={"name": "Dev Org", "company_email": "ops@devorg.example.com"},
        )
        self.assertEqual(org_resp.status_code, 201, org_resp.text)
        self.org_id = org_resp.json()["id"]

        with Session(self.engine) as db:
            org = db.get(Organization, UUID(self.org_id))
            org.status = "active"
            org.is_active = True
            db.commit()

        self.owner_org_headers = {
            **self.owner_headers,
            "X-Organization-ID": self.org_id,
        }

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.engine.dispose()

    def test_settings_defaults_and_non_local_environments_never_enable_dev_features(self) -> None:
        default_settings = Settings(_env_file=None)
        self.assertFalse(default_settings.dev_expose_invitation_token)
        self.assertFalse(default_settings.dev_allow_self_email_verification)
        self.assertFalse(default_settings.can_expose_dev_invitation_token)
        self.assertFalse(default_settings.can_dev_self_verify_email)

        for env_name in ("production", "staging", "test"):
            s = Settings(
                _env_file=None,
                environment=env_name,
                debug=True,
                dev_expose_invitation_token=True,
                dev_allow_self_email_verification=True,
            )
            self.assertFalse(s.debug_enabled)
            self.assertFalse(s.can_expose_dev_invitation_token)
            self.assertFalse(s.can_dev_self_verify_email)

    def test_invitation_token_not_exposed_when_either_condition_is_false(self) -> None:
        cases = [
            ("development", False, False, "a@example.com"),
            ("development", True, False, "b@example.com"),
            ("development", False, True, "c@example.com"),
            ("staging", True, True, "d@example.com"),
        ]
        for env_name, debug_flag, expose_flag, invite_email in cases:
            with (
                patch.object(settings, "environment", env_name),
                patch.object(settings, "debug", debug_flag),
                patch.object(settings, "dev_expose_invitation_token", expose_flag),
            ):
                if env_name == "staging":
                    # staging is rejected by invite_employee's dev-only env guard (503)
                    resp = self.client.post(
                        "/api/v1/organization/invitations",
                        headers=self.owner_org_headers,
                        json={"email": invite_email, "role_ids": [], "department_ids": []},
                    )
                    self.assertEqual(resp.status_code, 503, resp.text)
                    continue

                resp = self.client.post(
                    "/api/v1/organization/invitations",
                    headers=self.owner_org_headers,
                    json={"email": invite_email, "role_ids": [], "department_ids": []},
                )
                self.assertEqual(resp.status_code, 201, resp.text)
                body = resp.json()
                self.assertNotIn("dev_invitation_token", body)

                with Session(self.engine) as db:
                    inv = db.scalar(
                        select(OrganizationInvitation).where(
                            OrganizationInvitation.email == invite_email
                        )
                    )
                    self.assertIsNotNone(inv)
                    self.assertEqual(len(inv.token_hash), 64)

    def test_invitation_token_exposed_only_when_both_dev_conditions_true_and_hashed_in_db(self) -> None:
        with (
            patch.object(settings, "environment", "development"),
            patch.object(settings, "debug", True),
            patch.object(settings, "dev_expose_invitation_token", True),
            patch.object(settings, "dev_allow_self_email_verification", True),
        ):
            inv_resp = self.client.post(
                "/api/v1/organization/invitations",
                headers=self.owner_org_headers,
                json={"email": "employee@example.com", "role_ids": [], "department_ids": []},
            )
            self.assertEqual(inv_resp.status_code, 201, inv_resp.text)
            token = inv_resp.json().get("dev_invitation_token")
            self.assertIsInstance(token, str)
            self.assertGreaterEqual(len(token), 40)

            with Session(self.engine) as db:
                inv = db.scalar(
                    select(OrganizationInvitation).where(
                        OrganizationInvitation.email == "employee@example.com"
                    )
                )
                self.assertIsNotNone(inv)
                self.assertNotEqual(inv.token_hash, token)
                self.assertEqual(
                    inv.token_hash, hashlib.sha256(token.encode()).hexdigest()
                )

            # Unverified employee cannot accept yet
            unverified_accept = self.client.post(
                "/api/v1/organization-invitations/accept",
                headers=self.employee_headers,
                json={"token": token},
            )
            self.assertEqual(unverified_accept.status_code, 409, unverified_accept.text)

            # Self-verify authenticated employee
            verify_resp = self.client.post(
                "/api/v1/auth/dev/verify-email",
                headers=self.employee_headers,
            )
            self.assertEqual(verify_resp.status_code, 200, verify_resp.text)
            self.assertTrue(verify_resp.json()["email_verified"])
            self.assertEqual(verify_resp.json()["email"], "employee@example.com")

            # Other user remains unverified
            with Session(self.engine) as db:
                other = db.get(User, self.other_user_id)
                self.assertFalse(other.email_verified)

            # Verified employee can now accept invitation
            accept_resp = self.client.post(
                "/api/v1/organization-invitations/accept",
                headers=self.employee_headers,
                json={"token": token},
            )
            self.assertEqual(accept_resp.status_code, 200, accept_resp.text)
            self.assertEqual(accept_resp.json()["organization_id"], self.org_id)
            self.assertEqual(accept_resp.json()["status"], "active")

    def test_dev_verify_email_security_gates_and_no_cross_user_verification(self) -> None:
        # Newly registered user is not auto-verified
        reg_resp = self.client.post(
            "/api/v1/auth/register",
            json={
                "name": "Fresh User",
                "email": "fresh@example.com",
                "password": "StrongPassword123!",
            },
        )
        self.assertEqual(reg_resp.status_code, 201, reg_resp.text)
        with Session(self.engine) as db:
            fresh = db.scalar(select(User).where(User.email == "fresh@example.com"))
            self.assertIsNotNone(fresh)
            self.assertFalse(fresh.email_verified)

        # Disabled when either debug=False, flag=False, or env is production/staging
        for env_name, debug_flag, verify_flag in (
            ("development", False, False),
            ("development", True, False),
            ("development", False, True),
            ("production", True, True),
            ("staging", True, True),
        ):
            with (
                patch.object(settings, "environment", env_name),
                patch.object(settings, "debug", debug_flag),
                patch.object(settings, "dev_allow_self_email_verification", verify_flag),
            ):
                resp = self.client.post(
                    "/api/v1/auth/dev/verify-email",
                    headers=self.employee_headers,
                )
                self.assertEqual(resp.status_code, 404, resp.text)

        with (
            patch.object(settings, "environment", "development"),
            patch.object(settings, "debug", True),
            patch.object(settings, "dev_allow_self_email_verification", True),
        ):
            # Unauthenticated rejected
            unauth = self.client.post("/api/v1/auth/dev/verify-email")
            self.assertEqual(unauth.status_code, 401, unauth.text)

            # Cross-user payload rejected
            cross_user = self.client.post(
                "/api/v1/auth/dev/verify-email",
                headers=self.employee_headers,
                json={"user_id": str(self.other_user_id)},
            )
            self.assertEqual(cross_user.status_code, 422, cross_user.text)

            with Session(self.engine) as db:
                other = db.get(User, self.other_user_id)
                self.assertFalse(other.email_verified)


if __name__ == "__main__":
    unittest.main()
