"""Phase 4 tenant administration tests; all persistence is isolated SQLite."""
import unittest
import tempfile
import threading
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.rate_limit import limiter
from app.database.base import Base
from app.database.connection import get_db
from app.main import app
from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.identity.models import User
from app.modules.identity.security import hash_password
from app.modules.organizations.admin_service import (
    AdministrationError, accept_invitation, change_department_parent,
    create_invitation, deactivate_department, set_membership_status,
)
from app.modules.organizations.models import (
    AuditEvent, Department, DepartmentMembership, Organization,
    OrganizationMembership,
)


class Phase4AdministrationTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        @event.listens_for(self.engine, "connect")
        def fk(dbapi_connection, _):
            cursor = dbapi_connection.cursor(); cursor.execute("PRAGMA foreign_keys=ON"); cursor.close()
        Base.metadata.create_all(self.engine)
        self.previous = app.dependency_overrides.copy()
        def override_db():
            with Session(self.engine) as session: yield session
        app.dependency_overrides[get_db] = override_db
        self.client = TestClient(app); self.client.__enter__()
        self.owner = self.create_user("owner-phase4@example.com")
        response = self.client.post("/api/v1/organizations", json={
            "name": "Phase Four Co", "company_email": "phase4@example.com"}, headers=self.auth(self.owner))
        self.assertEqual(response.status_code, 201, response.text)
        self.org_id = UUID(response.json()["id"])
        with Session(self.engine) as db:
            org = db.get(Organization, self.org_id); org.status = "active"; org.is_active = True
            self.owner_member = db.scalar(select(OrganizationMembership).where(
                OrganizationMembership.organization_id == self.org_id))
            db.commit(); self.owner_membership_id = self.owner_member.id

    def tearDown(self):
        self.client.__exit__(None, None, None)
        app.dependency_overrides.clear(); app.dependency_overrides.update(self.previous)
        self.engine.dispose()

    def create_user(self, email):
        response = self.client.post("/api/v1/auth/register", json={
            "name": email.split("@")[0], "email": email, "password": "long-enough-phase4-password"})
        self.assertEqual(response.status_code, 201, response.text)
        token = self.client.post("/api/v1/auth/login", json={
            "email": email, "password": "long-enough-phase4-password"}).json()["access_token"]
        return {"id": response.json()["id"], "token": token, "email": email}

    def auth(self, user):
        headers = {"Authorization": f"Bearer {user['token']}"}
        if hasattr(self, "org_id"):
            headers["X-Organization-ID"] = str(self.org_id)
        return headers

    def add_member(self, email="worker-phase4@example.com"):
        user = self.create_user(email)
        with Session(self.engine) as db:
            member = OrganizationMembership(organization_id=self.org_id, user_id=UUID(user["id"]), status="active")
            db.add(member); db.commit(); db.refresh(member); member_id = member.id
        return user, member_id

    def test_context_lists_user_orgs_and_rejects_foreign_selection(self):
        response = self.client.get("/api/v1/me/organizations", headers=self.auth(self.owner))
        self.assertEqual(response.status_code, 200); self.assertEqual(response.json()[0]["id"], str(self.org_id))
        stranger = self.create_user("stranger-phase4@example.com")
        response = self.client.post("/api/v1/me/organization-context", headers={
            **self.auth(stranger), "X-Organization-ID": str(self.org_id)})
        self.assertEqual(response.status_code, 404)

    def test_last_owner_cannot_be_deactivated_and_transfer_is_ordered(self):
        _new_user, new_member_id = self.add_member()
        forbidden = self.client.patch(f"/api/v1/organization/memberships/{self.owner_membership_id}",
            json={"status": "removed"}, headers=self.auth(self.owner))
        self.assertEqual(forbidden.status_code, 409)
        result = self.client.post(f"/api/v1/organization/memberships/{new_member_id}/transfer-owner",
                                  headers=self.auth(self.owner))
        self.assertEqual(result.status_code, 200, result.text)
        with Session(self.engine) as db:
            owner_role = db.scalar(select(Role).where(Role.organization_id == self.org_id, Role.name == "Owner"))
            self.assertIsNotNone(db.get(MembershipRole, (self.org_id, new_member_id, owner_role.id)))
            self.assertIsNone(db.get(MembershipRole, (self.org_id, self.owner_membership_id, owner_role.id)))
        denied = self.client.post(f"/api/v1/organization/memberships/{self.owner_membership_id}/transfer-owner",
                                  headers=self.auth(self.owner))
        self.assertEqual(denied.status_code, 403)

    def test_invitation_token_is_hashed_single_use_and_requires_verified_matching_email(self):
        invited = self.create_user("new-employee-phase4@example.com")
        with Session(self.engine) as db:
            actor = db.get(User, UUID(self.owner["id"]))
            actor_member = db.get(OrganizationMembership, self.owner_membership_id)
            invitation, raw = create_invitation(db, actor=actor, org=db.get(Organization, self.org_id),
                actor_membership=actor_member, email=" New-Employee-Phase4@Example.Com ",
                role_ids=[], department_ids=[])
            self.assertNotEqual(invitation.token_hash, raw)
            db.commit()
        stranger = self.create_user("not-invited-phase4@example.com")
        with Session(self.engine) as db:
            user = db.get(User, UUID(stranger["id"])); user.email_verified = True; db.commit()
        with Session(self.engine) as db:
            with self.assertRaises(AdministrationError):
                accept_invitation(db, actor=db.get(User, UUID(stranger["id"])), raw_token=raw)
        with Session(self.engine) as db:
            user = db.get(User, UUID(invited["id"])); user.email_verified = True; db.commit()
        with Session(self.engine) as db:
            member = accept_invitation(db, actor=db.get(User, UUID(invited["id"])), raw_token=raw)
            self.assertEqual(member.user_id, UUID(invited["id"]))
        with Session(self.engine) as db:
            with self.assertRaises(AdministrationError):
                accept_invitation(db, actor=db.get(User, UUID(invited["id"])), raw_token=raw)

    def test_unverified_account_cannot_accept_invitation(self):
        invited = self.create_user("unverified-phase4@example.com")
        with Session(self.engine) as db:
            invitation, raw = create_invitation(db, actor=db.get(User, UUID(self.owner["id"])),
                org=db.get(Organization, self.org_id), actor_membership=db.get(OrganizationMembership, self.owner_membership_id),
                email=invited["email"], role_ids=[], department_ids=[]); db.commit()
        with Session(self.engine) as db, self.assertRaises(AdministrationError):
            accept_invitation(db, actor=db.get(User, UUID(invited["id"])), raw_token=raw)

    def test_cross_tenant_management_and_permission_escalation_are_denied(self):
        other_user = self.create_user("other-company-phase4@example.com")
        with Session(self.engine) as db:
            other_org = Organization(name="Other", slug="other-phase4", status="active", is_active=True)
            db.add(other_org); db.flush()
            foreign_dept = Department(organization_id=other_org.id, name="Foreign")
            db.add(foreign_dept); db.commit(); foreign_id = foreign_dept.id
            self.assertNotEqual(other_org.id, self.org_id)
        response = self.client.patch(f"/api/v1/organization/departments/{foreign_id}", json={
            "name": "Attempt", "parent_department_id": None}, headers=self.auth(self.owner))
        self.assertEqual(response.status_code, 404)
        with Session(self.engine) as db:
            actor = db.get(User, UUID(self.owner["id"]))
            actor_member = db.get(OrganizationMembership, self.owner_membership_id)
            restricted = Permission(code="payroll.export", description="Restricted")
            platform_permission = Permission(code="platform:bootstrap", description="Platform only")
            db.add_all([restricted, platform_permission]); db.commit(); restricted_id = restricted.id
            # Owner does not hold this deliberately unseeded permission.
            response = self.client.post("/api/v1/organization/roles", json={
                "name": "Escalation", "permission_ids": [str(restricted_id)]}, headers=self.auth(self.owner))
            self.assertEqual(response.status_code, 409)
            listed = self.client.get("/api/v1/organization/permissions", headers=self.auth(self.owner))
            self.assertEqual(listed.status_code, 200)
            self.assertNotIn("platform:bootstrap", {p["code"] for p in listed.json()})
            self.assertIsNotNone(actor_member)

    def test_department_cycle_and_competing_hierarchy_changes(self):
        with Session(self.engine) as db:
            first = Department(organization_id=self.org_id, name="First")
            second = Department(organization_id=self.org_id, name="Second")
            db.add_all([first, second]); db.commit(); first_id, second_id = first.id, second.id
        # Two independently committed hierarchy edits model concurrent writers:
        # after writer one commits A -> B, writer two's fresh read must reject B -> A.
        with Session(self.engine) as db:
            change_department_parent(db, org=db.get(Organization, self.org_id),
                                     department=db.get(Department, first_id), parent_id=second_id)
            db.commit()
        with Session(self.engine) as db:
            with self.assertRaises(AdministrationError):
                change_department_parent(db, org=db.get(Organization, self.org_id),
                                         department=db.get(Department, second_id), parent_id=first_id)

    def test_concurrent_department_reparents_never_commit_a_cycle(self):
        # Two independent SQLite connections race opposite parent changes. SQLite
        # does not implement SELECT FOR UPDATE, so this validates the service race
        # outcome but not InnoDB's row-lock scheduling.
        with tempfile.TemporaryDirectory() as directory:
            race_engine = create_engine(f"sqlite+pysqlite:///{directory}/race.db", connect_args={"timeout": 2})
            @event.listens_for(race_engine, "connect")
            def race_fk(connection, _):
                cursor = connection.cursor(); cursor.execute("PRAGMA foreign_keys=ON"); cursor.close()
            Base.metadata.create_all(race_engine)
            with Session(race_engine) as db:
                org = Organization(name="Race Org", slug="race-org", status="active", is_active=True)
                db.add(org); db.flush()
                a, b = Department(organization_id=org.id, name="Race A"), Department(organization_id=org.id, name="Race B")
                db.add_all([a, b]); db.commit(); race_org_id, a_id, b_id = org.id, a.id, b.id
            barrier = threading.Barrier(2)
            outcomes: list[str] = []
            def reparent(department_id, parent_id):
                try:
                    barrier.wait(timeout=5)
                    with Session(race_engine) as db:
                        change_department_parent(db, org=db.get(Organization, race_org_id),
                            department=db.get(Department, department_id), parent_id=parent_id)
                        db.commit(); outcomes.append("committed")
                except Exception:
                    outcomes.append("aborted")
            threads = [threading.Thread(target=reparent, args=(a_id, b_id), name="hierarchy-race-a"),
                       threading.Thread(target=reparent, args=(b_id, a_id), name="hierarchy-race-b")]
            for thread in threads: thread.start()
            for thread in threads: thread.join(timeout=10)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertIn("aborted", outcomes)
            with Session(race_engine) as db:
                parent_by_id = {d.id: d.parent_department_id for d in db.scalars(
                    select(Department).where(Department.organization_id == race_org_id)).all()}
                self.assertFalse(parent_by_id[a_id] == b_id and parent_by_id[b_id] == a_id)
            race_engine.dispose()

    def test_department_deactivation_requires_children_and_assignments_reassigned(self):
        with Session(self.engine) as db:
            parent = Department(organization_id=self.org_id, name="Parent")
            db.add(parent); db.flush()
            child = Department(organization_id=self.org_id, name="Child", parent_department_id=parent.id)
            db.add(child); db.commit(); parent_id, child_id = parent.id, child.id
        with Session(self.engine) as db:
            with self.assertRaises(AdministrationError):
                deactivate_department(db, actor=db.get(User, UUID(self.owner["id"])),
                    org=db.get(Organization, self.org_id), department=db.get(Department, parent_id))
        with Session(self.engine) as db:
            db.get(Department, child_id).parent_department_id = None; db.commit()
        _employee, member_id = self.add_member("dept-assignee-phase4@example.com")
        with Session(self.engine) as db:
            db.add(DepartmentMembership(organization_id=self.org_id,
                membership_id=member_id, department_id=parent_id)); db.commit()
        with Session(self.engine) as db:
            with self.assertRaises(AdministrationError):
                deactivate_department(db, actor=db.get(User, UUID(self.owner["id"])),
                    org=db.get(Organization, self.org_id), department=db.get(Department, parent_id))

    def test_audit_events_are_append_only_and_do_not_embed_secrets(self):
        event = AuditEvent(organization_id=self.org_id, actor_user_id=UUID(self.owner["id"]),
            action="test.event", entity_type="membership", entity_id="safe-id", metadata_json='{"state":"active"}')
        with Session(self.engine) as db:
            db.add(event); db.commit(); event_id = event.id
        from app.modules.organizations.models import ImmutableAuditEventError
        with Session(self.engine) as db:
            stored = db.get(AuditEvent, event_id); stored.metadata_json = '{"password":"secret"}'
            with self.assertRaises(ImmutableAuditEventError): db.flush()


if __name__ == "__main__": unittest.main()
