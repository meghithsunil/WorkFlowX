"""Organization onboarding and platform review API tests using isolated SQLite."""

import unittest
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register shared model metadata
from app.core.rate_limit import limiter
from app.database.base import Base
from app.database.connection import get_db
from app.main import app
from app.modules.access.models import (
    MembershipRole,
    Permission,
    ProtectedSystemRoleError,
    Role,
)
from app.modules.identity.models import User
from app.modules.organizations.models import (
    Organization,
    OrganizationApplication,
    OrganizationMembership,
)
from app.modules.organizations.service import OWNER_PERMISSION_DEFINITIONS
from app.modules.platform_admin.models import PlatformAdministrator


class OrganizationOnboardingTests(unittest.TestCase):
    def setUp(self) -> None:
        limiter.reset()
        self.engine = create_engine(
            "sqlite+pysqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @event.listens_for(self.engine, "connect")
        def enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        Base.metadata.create_all(self.engine)
        self.previous_overrides = app.dependency_overrides.copy()

        def override_get_db():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(app)
        self.client.__enter__()
        self.owner = self.create_user("owner@example.com", "Company Owner")

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self.previous_overrides)
        self.engine.dispose()

    def create_user(self, email: str, name: str) -> dict[str, str]:
        registered = self.client.post(
            "/api/v1/auth/register",
            json={
                "name": name,
                "email": email,
                "password": "a-correct-horse-battery",
            },
        )
        self.assertEqual(registered.status_code, 201, registered.text)
        login = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "a-correct-horse-battery"},
        )
        self.assertEqual(login.status_code, 200, login.text)
        return {"id": registered.json()["id"], "token": login.json()["access_token"]}

    @staticmethod
    def auth(user: dict[str, str]) -> dict[str, str]:
        return {"Authorization": f"Bearer {user['token']}"}

    def company_payload(self, **overrides) -> dict[str, str]:
        payload = {
            "name": "Northwind Systems",
            "company_email": "contact@northwind.example",
            "company_phone": "+1-555-0100",
            "website": "https://northwind.example",
        }
        payload.update(overrides)
        return payload

    def promote_to_platform_admin(self, user: dict[str, str]) -> UUID:
        with Session(self.engine) as session:
            admin = PlatformAdministrator(user_id=UUID(user["id"]), is_active=True)
            session.add(admin)
            session.commit()
            return admin.id

    def test_self_service_creates_pending_org_active_owner_and_protected_role(self):
        response = self.client.post(
            "/api/v1/organizations",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        organization = response.json()
        self.assertEqual(organization["status"], "pending_verification")
        self.assertFalse(organization["is_active"])
        self.assertEqual(organization["registration_mode"], "self_service")

        membership_response = self.client.get(
            f"/api/v1/organizations/{organization['id']}/memberships/me",
            headers=self.auth(self.owner),
        )
        self.assertEqual(membership_response.status_code, 200)
        self.assertEqual(membership_response.json()["status"], "active")
        self.assertEqual(membership_response.json()["roles"], ["Owner"])

        detail = self.client.get(
            f"/api/v1/organizations/{organization['id']}",
            headers=self.auth(self.owner),
        )
        self.assertEqual(detail.status_code, 200)
        with Session(self.engine) as session:
            org = session.get(Organization, UUID(organization["id"]))
            membership = session.scalar(
                select(OrganizationMembership).where(
                    OrganizationMembership.organization_id == org.id
                )
            )
            role = session.scalar(
                select(Role).where(Role.organization_id == org.id)
            )
            grants = set(
                session.scalars(
                    select(Permission.code)
                    .join(Role.permissions)
                    .where(Role.id == role.id)
                )
            )
            assignment = session.get(
                MembershipRole, (org.id, membership.id, role.id)
            )
            self.assertEqual(membership.user_id, UUID(self.owner["id"]))
            self.assertTrue(role.is_system)
            self.assertIsNotNone(assignment)
        self.assertIn("organization.manage", grants)
        self.assertIn("organization.members.manage", grants)

    def test_duplicate_company_email_is_normalized_and_rejected(self):
        first = self.client.post(
            "/api/v1/organizations",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        )
        self.assertEqual(first.status_code, 201, first.text)
        duplicate = self.client.post(
            "/api/v1/organizations",
            json=self.company_payload(company_email=" CONTACT@NORTHWIND.EXAMPLE "),
            headers=self.auth(self.owner),
        )
        self.assertEqual(duplicate.status_code, 409)

    def test_enterprise_application_submission_records_applicant(self):
        response = self.client.post(
            "/api/v1/organization-applications",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["status"], "PENDING")
        self.assertEqual(body["applicant_name"], "Company Owner")
        self.assertEqual(body["applicant_email"], "owner@example.com")
        self.assertIsNotNone(body["submitted_at"])
        self.assertIsNone(body["reviewed_at"])

    def test_only_one_pending_application_per_normalized_company_email(self):
        first = self.client.post(
            "/api/v1/organization-applications",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        )
        duplicate = self.client.post(
            "/api/v1/organization-applications",
            json=self.company_payload(company_email=" CONTACT@NORTHWIND.EXAMPLE "),
            headers=self.auth(self.owner),
        )
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(duplicate.status_code, 409)

    def test_organization_admin_cannot_review_platform_application(self):
        application = self.client.post(
            "/api/v1/organization-applications",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        ).json()
        response = self.client.post(
            f"/api/v1/platform/organization-applications/{application['id']}/approve",
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 403)

    def test_approved_application_atomically_creates_same_owner_structure(self):
        application = self.client.post(
            "/api/v1/organization-applications",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        ).json()
        platform_user = self.create_user("platform@example.com", "Platform Reviewer")
        admin_id = self.promote_to_platform_admin(platform_user)

        approved = self.client.post(
            f"/api/v1/platform/organization-applications/{application['id']}/approve",
            headers=self.auth(platform_user),
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        body = approved.json()
        self.assertEqual(body["status"], "APPROVED")
        self.assertIsNotNone(body["reviewed_at"])
        self.assertIsNotNone(body["organization_id"])

        with Session(self.engine) as session:
            organization = session.get(Organization, UUID(body["organization_id"]))
            membership = session.scalar(
                select(OrganizationMembership).where(
                    OrganizationMembership.organization_id == organization.id
                )
            )
            role = session.scalar(
                select(Role).where(Role.organization_id == organization.id)
            )
            application_row = session.get(
                OrganizationApplication, UUID(application["id"])
            )
            self.assertEqual(organization.registration_mode, "enterprise")
            self.assertEqual(organization.status, "pending_verification")
            self.assertFalse(organization.is_active)
            self.assertEqual(membership.user_id, UUID(self.owner["id"]))
            self.assertEqual(membership.status, "active")
            self.assertTrue(role.is_system)
            self.assertEqual(application_row.reviewed_by_platform_admin_id, admin_id)

        duplicate = self.client.post(
            f"/api/v1/platform/organization-applications/{application['id']}/approve",
            headers=self.auth(platform_user),
        )
        self.assertEqual(duplicate.status_code, 409)

    def test_rejection_preserves_application_and_review_history(self):
        application = self.client.post(
            "/api/v1/organization-applications",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        ).json()
        platform_user = self.create_user("reviewer@example.com", "Reviewer")
        admin_id = self.promote_to_platform_admin(platform_user)
        rejected = self.client.post(
            f"/api/v1/platform/organization-applications/{application['id']}/reject",
            json={"reason": "Please provide additional company registration details."},
            headers=self.auth(platform_user),
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["status"], "REJECTED")
        self.assertEqual(
            rejected.json()["rejection_reason"],
            "Please provide additional company registration details.",
        )
        self.assertIsNotNone(rejected.json()["reviewed_at"])
        with Session(self.engine) as session:
            stored = session.get(OrganizationApplication, UUID(application["id"]))
            self.assertEqual(stored.reviewed_by_platform_admin_id, admin_id)
            self.assertIsNone(stored.organization_id)

    def test_cross_organization_reads_are_not_authorized_by_supplied_id(self):
        created = self.client.post(
            "/api/v1/organizations",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        ).json()
        other = self.create_user("other@example.com", "Other User")
        organization_id = created["id"]
        detail = self.client.get(
            f"/api/v1/organizations/{organization_id}", headers=self.auth(other)
        )
        membership = self.client.get(
            f"/api/v1/organizations/{organization_id}/memberships/me",
            headers=self.auth(other),
        )
        self.assertEqual(detail.status_code, 404)
        self.assertEqual(membership.status_code, 404)

    def test_pending_organization_fails_normal_business_operation_guard(self):
        response = self.client.post(
            "/api/v1/organizations",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        )
        organization_id = UUID(response.json()["id"])
        from app.modules.organizations.service import require_active_organization

        with Session(self.engine) as session:
            organization = session.get(Organization, organization_id)
            with self.assertRaises(PermissionError):
                require_active_organization(organization)

    def test_database_rejects_inconsistent_lifecycle_flags(self):
        with Session(self.engine) as session:
            session.add(
                Organization(
                    name="Invalid State",
                    slug="invalid-state",
                    company_email="invalid@example.com",
                    registration_mode="self_service",
                    status="pending_verification",
                    is_active=True,
                )
            )
            with self.assertRaises(IntegrityError):
                session.flush()
            session.rollback()

    def test_owner_system_role_cannot_be_modified_or_deleted(self):
        created = self.client.post(
            "/api/v1/organizations",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        ).json()
        with Session(self.engine) as session:
            role = session.scalar(
                select(Role).where(Role.organization_id == UUID(created["id"]))
            )
            role.name = "Compromised Owner"
            with self.assertRaises(ProtectedSystemRoleError):
                session.flush()
            session.rollback()

    def test_memberships_me_returns_effective_permissions_and_enforces_isolation(self):
        created = self.client.post(
            "/api/v1/organizations",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        ).json()
        org_id = created["id"]

        # Owner receives all Owner effective permissions and existing fields
        owner_resp = self.client.get(
            f"/api/v1/organizations/{org_id}/memberships/me",
            headers=self.auth(self.owner),
        )
        self.assertEqual(owner_resp.status_code, 200, owner_resp.text)
        owner_body = owner_resp.json()
        self.assertEqual(owner_body["organization_id"], org_id)
        self.assertEqual(owner_body["status"], "active")
        self.assertEqual(owner_body["roles"], ["Owner"])
        expected_owner_perms = sorted(code for code, _ in OWNER_PERMISSION_DEFINITIONS)
        self.assertEqual(owner_body["permissions"], expected_owner_perms)

        limiter.reset()
        admin_user = self.create_user("org-admin@example.com", "Org Admin")
        employee_user = self.create_user("employee@example.com", "Employee")
        inactive_user = self.create_user("inactive@example.com", "Inactive")
        other_org_admin = self.create_user("foreign-admin@example.com", "Foreign Admin")

        other_org_resp = self.client.post(
            "/api/v1/organizations",
            json={"name": "Foreign Corp", "company_email": "ops@foreign.example.com"},
            headers=self.auth(other_org_admin),
        )
        self.assertEqual(other_org_resp.status_code, 201, other_org_resp.text)
        other_org = other_org_resp.json()

        with Session(self.engine) as session:
            perm_members = session.scalar(
                select(Permission).where(Permission.code == "organization.members.manage")
            )
            perm_approve = session.scalar(
                select(Permission).where(Permission.code == "approvals.approve.department")
            )
            admin_role = Role(
                organization_id=UUID(org_id),
                name="Org Admin",
                is_system=False,
                is_active=True,
            )
            admin_role.permissions = [perm_members]
            inactive_role = Role(
                organization_id=UUID(org_id),
                name="Inactive Role",
                is_system=False,
                is_active=False,
            )
            inactive_role.permissions = [perm_approve]
            emp_role = Role(
                organization_id=UUID(org_id),
                name="Approver",
                is_system=False,
                is_active=True,
            )
            emp_role.permissions = [perm_approve]

            admin_m = OrganizationMembership(
                organization_id=UUID(org_id),
                user_id=UUID(admin_user["id"]),
                status="active",
            )
            emp_m = OrganizationMembership(
                organization_id=UUID(org_id),
                user_id=UUID(employee_user["id"]),
                status="active",
            )
            inactive_m = OrganizationMembership(
                organization_id=UUID(org_id),
                user_id=UUID(inactive_user["id"]),
                status="inactive",
            )
            session.add_all([admin_role, inactive_role, emp_role, admin_m, emp_m, inactive_m])
            session.flush()
            session.add_all([
                MembershipRole(
                    organization_id=UUID(org_id),
                    membership_id=admin_m.id,
                    role_id=admin_role.id,
                ),
                MembershipRole(
                    organization_id=UUID(org_id),
                    membership_id=admin_m.id,
                    role_id=inactive_role.id,
                ),
                MembershipRole(
                    organization_id=UUID(org_id),
                    membership_id=emp_m.id,
                    role_id=emp_role.id,
                ),
                MembershipRole(
                    organization_id=UUID(org_id),
                    membership_id=inactive_m.id,
                    role_id=emp_role.id,
                ),
            ])
            session.commit()

        # Org Admin receives only active granted permissions (not inactive role or Owner-only)
        admin_resp = self.client.get(
            f"/api/v1/organizations/{org_id}/memberships/me",
            headers=self.auth(admin_user),
        )
        self.assertEqual(admin_resp.status_code, 200, admin_resp.text)
        self.assertEqual(admin_resp.json()["permissions"], ["organization.members.manage"])
        self.assertNotIn("Owner", admin_resp.json()["roles"])

        # Employee receives only their assigned permissions
        emp_resp = self.client.get(
            f"/api/v1/organizations/{org_id}/memberships/me",
            headers=self.auth(employee_user),
        )
        self.assertEqual(emp_resp.status_code, 200, emp_resp.text)
        self.assertEqual(emp_resp.json()["roles"], ["Approver"])
        self.assertEqual(emp_resp.json()["permissions"], ["approvals.approve.department"])

        # Inactive membership is rejected
        inactive_resp = self.client.get(
            f"/api/v1/organizations/{org_id}/memberships/me",
            headers=self.auth(inactive_user),
        )
        self.assertEqual(inactive_resp.status_code, 404, inactive_resp.text)

        # Cross-organization access is rejected
        cross_resp = self.client.get(
            f"/api/v1/organizations/{org_id}/memberships/me",
            headers=self.auth(other_org_admin),
        )
        self.assertEqual(cross_resp.status_code, 404, cross_resp.text)
        foreign_resp = self.client.get(
            f"/api/v1/organizations/{other_org['id']}/memberships/me",
            headers=self.auth(self.owner),
        )
        self.assertEqual(foreign_resp.status_code, 404, foreign_resp.text)

        with Session(self.engine) as session:
            role = session.scalar(
                select(Role).where(Role.organization_id == UUID(created["id"]))
            )
            session.delete(role)
            with self.assertRaises(ProtectedSystemRoleError):
                session.flush()
            session.rollback()

    def test_memberships_me_returns_effective_permissions_and_enforces_isolation(self):
        created = self.client.post(
            "/api/v1/organizations",
            json=self.company_payload(),
            headers=self.auth(self.owner),
        ).json()
        org_id = created["id"]

        # Owner receives all Owner effective permissions and existing fields
        owner_resp = self.client.get(
            f"/api/v1/organizations/{org_id}/memberships/me",
            headers=self.auth(self.owner),
        )
        self.assertEqual(owner_resp.status_code, 200, owner_resp.text)
        owner_body = owner_resp.json()
        self.assertEqual(owner_body["organization_id"], org_id)
        self.assertEqual(owner_body["status"], "active")
        self.assertEqual(owner_body["roles"], ["Owner"])
        expected_owner_perms = sorted(code for code, _ in OWNER_PERMISSION_DEFINITIONS)
        self.assertEqual(owner_body["permissions"], expected_owner_perms)

        limiter.reset()
        admin_user = self.create_user("org-admin@example.com", "Org Admin")
        employee_user = self.create_user("employee@example.com", "Employee")
        inactive_user = self.create_user("inactive@example.com", "Inactive")
        other_org_admin = self.create_user("foreign-admin@example.com", "Foreign Admin")

        other_org_resp = self.client.post(
            "/api/v1/organizations",
            json={"name": "Foreign Corp", "company_email": "ops@foreign.example.com"},
            headers=self.auth(other_org_admin),
        )
        self.assertEqual(other_org_resp.status_code, 201, other_org_resp.text)
        other_org = other_org_resp.json()

        with Session(self.engine) as session:
            perm_members = session.scalar(
                select(Permission).where(Permission.code == "organization.members.manage")
            )
            perm_approve = session.scalar(
                select(Permission).where(Permission.code == "approvals.approve.department")
            )
            admin_role = Role(
                organization_id=UUID(org_id),
                name="Org Admin",
                is_system=False,
                is_active=True,
            )
            admin_role.permissions = [perm_members]
            inactive_role = Role(
                organization_id=UUID(org_id),
                name="Inactive Role",
                is_system=False,
                is_active=False,
            )
            inactive_role.permissions = [perm_approve]
            emp_role = Role(
                organization_id=UUID(org_id),
                name="Approver",
                is_system=False,
                is_active=True,
            )
            emp_role.permissions = [perm_approve]

            admin_m = OrganizationMembership(
                organization_id=UUID(org_id),
                user_id=UUID(admin_user["id"]),
                status="active",
            )
            emp_m = OrganizationMembership(
                organization_id=UUID(org_id),
                user_id=UUID(employee_user["id"]),
                status="active",
            )
            inactive_m = OrganizationMembership(
                organization_id=UUID(org_id),
                user_id=UUID(inactive_user["id"]),
                status="inactive",
            )
            session.add_all([admin_role, inactive_role, emp_role, admin_m, emp_m, inactive_m])
            session.flush()
            session.add_all([
                MembershipRole(
                    organization_id=UUID(org_id),
                    membership_id=admin_m.id,
                    role_id=admin_role.id,
                ),
                MembershipRole(
                    organization_id=UUID(org_id),
                    membership_id=admin_m.id,
                    role_id=inactive_role.id,
                ),
                MembershipRole(
                    organization_id=UUID(org_id),
                    membership_id=emp_m.id,
                    role_id=emp_role.id,
                ),
                MembershipRole(
                    organization_id=UUID(org_id),
                    membership_id=inactive_m.id,
                    role_id=emp_role.id,
                ),
            ])
            session.commit()

        # Org Admin receives only active granted permissions (not inactive role or Owner-only)
        admin_resp = self.client.get(
            f"/api/v1/organizations/{org_id}/memberships/me",
            headers=self.auth(admin_user),
        )
        self.assertEqual(admin_resp.status_code, 200, admin_resp.text)
        self.assertEqual(admin_resp.json()["permissions"], ["organization.members.manage"])
        self.assertNotIn("Owner", admin_resp.json()["roles"])

        # Employee receives only their assigned permissions
        emp_resp = self.client.get(
            f"/api/v1/organizations/{org_id}/memberships/me",
            headers=self.auth(employee_user),
        )
        self.assertEqual(emp_resp.status_code, 200, emp_resp.text)
        self.assertEqual(emp_resp.json()["roles"], ["Approver"])
        self.assertEqual(emp_resp.json()["permissions"], ["approvals.approve.department"])

        # Inactive membership is rejected
        inactive_resp = self.client.get(
            f"/api/v1/organizations/{org_id}/memberships/me",
            headers=self.auth(inactive_user),
        )
        self.assertEqual(inactive_resp.status_code, 404, inactive_resp.text)

        # Cross-organization access is rejected
        cross_resp = self.client.get(
            f"/api/v1/organizations/{org_id}/memberships/me",
            headers=self.auth(other_org_admin),
        )
        self.assertEqual(cross_resp.status_code, 404, cross_resp.text)
        foreign_resp = self.client.get(
            f"/api/v1/organizations/{other_org['id']}/memberships/me",
            headers=self.auth(self.owner),
        )
        self.assertEqual(foreign_resp.status_code, 404, foreign_resp.text)


if __name__ == "__main__":
    unittest.main()
