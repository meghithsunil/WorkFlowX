"""Relationship and tenant-integrity tests for the initial domain models."""

import unittest
from datetime import UTC
from uuid import uuid4

from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.models  # noqa: F401 - register all tables in shared metadata
from app.database.base import Base
from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.identity.models import User
from app.modules.organizations.models import (
    Department,
    DepartmentMembership,
    Organization,
    OrganizationMembership,
)


class CoreModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")

        @event.listens_for(self.engine, "connect")
        def enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def test_membership_role_permission_and_department_relationships(self) -> None:
        organization = Organization(id=uuid4(), name="Northwind", slug="northwind")
        user = User(
            id=uuid4(),
            email="person@example.test",
            display_name="Example Person",
            password_hash="$argon2id$test-hash",
        )
        membership = OrganizationMembership(
            id=uuid4(), organization=organization, user=user
        )
        role = Role(
            id=uuid4(), organization=organization, name="Approver", is_system=False
        )
        permission = Permission(
            id=uuid4(), code="request.approve", description="Approve a request"
        )
        department = Department(
            id=uuid4(), organization=organization, name="Finance"
        )
        role.permissions.append(permission)
        membership.role_assignments.append(
            MembershipRole(
                membership=membership,
                role=role,
            )
        )
        membership.department_assignments.append(
            DepartmentMembership(
                membership=membership,
                department=department,
            )
        )

        self.session.add_all([organization, user, permission])
        self.session.commit()

        self.session.expire_all()
        loaded_membership = self.session.get(OrganizationMembership, membership.id)
        self.assertEqual(loaded_membership.user.email, "person@example.test")
        self.assertEqual(loaded_membership.role_assignments[0].role.name, "Approver")
        self.assertEqual(
            loaded_membership.role_assignments[0].role.permissions[0].code,
            "request.approve",
        )
        self.assertEqual(
            loaded_membership.department_assignments[0].department.name, "Finance"
        )
        self.assertIsNotNone(loaded_membership.created_at.tzinfo)
        self.assertEqual(loaded_membership.created_at.utcoffset(), UTC.utcoffset(None))
        self.assertEqual(role.organization_id, organization.id)

    def test_role_assignment_cannot_cross_organization_boundary(self) -> None:
        org_a = Organization(id=uuid4(), name="Org A", slug="org-a")
        org_b = Organization(id=uuid4(), name="Org B", slug="org-b")
        user = User(
            id=uuid4(),
            email="member@example.test",
            display_name="Member",
            password_hash="$argon2id$test-hash",
        )
        membership_a = OrganizationMembership(
            id=uuid4(), organization=org_a, user=user
        )
        role_b = Role(id=uuid4(), organization=org_b, name="Org B Role")
        self.session.add_all([org_a, org_b, user, membership_a, role_b])
        self.session.flush()

        self.session.add(
            MembershipRole(
                organization_id=org_a.id,
                membership_id=membership_a.id,
                role_id=role_b.id,
            )
        )
        with self.assertRaises(IntegrityError):
            self.session.flush()

    def test_user_can_join_multiple_organizations_but_not_twice_in_one(self) -> None:
        org_a = Organization(id=uuid4(), name="Org A", slug="org-a")
        org_b = Organization(id=uuid4(), name="Org B", slug="org-b")
        user = User(
            id=uuid4(),
            email="shared@example.test",
            display_name="Shared User",
            password_hash="$argon2id$test-hash",
        )
        membership_a = OrganizationMembership(
            id=uuid4(), organization=org_a, user=user
        )
        membership_b = OrganizationMembership(
            id=uuid4(), organization=org_b, user=user
        )
        self.session.add_all([org_a, org_b, user, membership_a, membership_b])
        self.session.flush()
        self.assertEqual(len(user.memberships), 2)

        duplicate_membership = OrganizationMembership(
            id=uuid4(), organization=org_a, user=user
        )
        self.session.add(duplicate_membership)
        with self.assertRaises(IntegrityError):
            self.session.flush()

    def test_custom_role_names_are_unique_per_organization(self) -> None:
        org_a = Organization(id=uuid4(), name="Org A", slug="org-a")
        org_b = Organization(id=uuid4(), name="Org B", slug="org-b")
        role_a = Role(id=uuid4(), organization=org_a, name="Reviewer")
        role_b = Role(id=uuid4(), organization=org_b, name="Reviewer")
        self.session.add_all([org_a, org_b, role_a, role_b])
        self.session.flush()
        self.assertNotEqual(role_a.organization_id, role_b.organization_id)

    def test_department_assignment_cannot_cross_organization_boundary(self) -> None:
        org_a = Organization(id=uuid4(), name="Org A", slug="org-a")
        org_b = Organization(id=uuid4(), name="Org B", slug="org-b")
        user = User(
            id=uuid4(),
            email="member@example.test",
            display_name="Member",
            password_hash="$argon2id$test-hash",
        )
        membership_a = OrganizationMembership(
            id=uuid4(), organization=org_a, user=user
        )
        department_b = Department(
            id=uuid4(), organization=org_b, name="Org B Department"
        )
        self.session.add_all([org_a, org_b, user, membership_a, department_b])
        self.session.flush()

        self.session.add(
            DepartmentMembership(
                organization_id=org_a.id,
                membership_id=membership_a.id,
                department_id=department_b.id,
            )
        )
        with self.assertRaises(IntegrityError):
            self.session.flush()

    def test_department_parent_cannot_cross_organization_boundary(self) -> None:
        org_a = Organization(id=uuid4(), name="Org A", slug="org-a")
        org_b = Organization(id=uuid4(), name="Org B", slug="org-b")
        parent_b = Department(
            id=uuid4(), organization=org_b, name="Parent in Org B"
        )
        child_a = Department(
            id=uuid4(),
            organization=org_a,
            name="Child in Org A",
            parent_department_id=parent_b.id,
        )
        self.session.add_all([org_a, org_b, parent_b, child_a])
        with self.assertRaises(IntegrityError):
            self.session.flush()


if __name__ == "__main__":
    unittest.main()
