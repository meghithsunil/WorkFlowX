"""Phase 5 request model, tenant constraint, audit, and permission tests."""

import unittest
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.models  # noqa: F401 - register all metadata for isolated tests
from app.database.base import Base
from app.modules.access.models import Permission, Role
from app.modules.audit.service import ALLOWED_AUDIT_METADATA, write_audit_event
from app.modules.identity.models import User
from app.modules.organizations.models import (
    AuditEvent,
    ImmutableAuditEventError,
    Organization,
    OrganizationMembership,
)
from app.modules.organizations.service import (
    APPROVAL_PERMISSION_DEFINITIONS,
    OWNER_PERMISSION_DEFINITIONS,
    backfill_owner_approval_permissions,
    backfill_owner_request_permissions,
    provision_organization,
)
from app.modules.requests.models import (
    BusinessRequest,
    ImmutablePublishedTemplateVersionError,
    RequestAttachment,
    RequestComment,
    RequestStatusHistory,
    RequestTemplate,
    RequestTemplateVersion,
    RequestType,
)
from app.modules.requests.permissions import REQUEST_PERMISSION_DEFINITIONS


class Phase5ModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _record) -> None:
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    def _fixture(self):
        org = Organization(id=uuid4(), name="Phase5", slug=f"p5-{uuid4().hex[:10]}")
        user = User(
            id=uuid4(), email=f"{uuid4().hex}@example.test", display_name="Request Owner",
            password_hash="$argon2id$test-only",
        )
        membership = OrganizationMembership(
            id=uuid4(), organization_id=org.id, user_id=user.id, status="active"
        )
        request_type = RequestType(
            id=uuid4(), organization_id=org.id, code="expense", name="Expense"
        )
        template = RequestTemplate(
            id=uuid4(), organization_id=org.id, request_type_id=request_type.id,
            slug="expense-form", name="Expense Form",
        )
        version = RequestTemplateVersion(
            id=uuid4(), organization_id=org.id, template_id=template.id,
            version_number=1, definition_version=1,
            form_definition={"type": "object", "properties": {"amount": {"type": "number"}}},
            status="PUBLISHED", created_by_membership_id=membership.id,
            published_at=datetime.now(UTC),
        )
        request = BusinessRequest(
            id=uuid4(), organization_id=org.id,
            requester_membership_id=membership.id, template_id=template.id,
            template_version_id=version.id, title="Travel expense",
            form_data={"amount": 120.5}, status="DRAFT",
        )
        return org, user, membership, request_type, template, version, request

    def test_all_seven_request_tables_are_registered(self) -> None:
        expected = {
            "request_types", "request_templates", "request_template_versions",
            "business_requests", "request_status_history", "request_comments",
            "request_attachments",
        }
        self.assertTrue(expected.issubset(Base.metadata.tables))
        for table_name in expected:
            table = Base.metadata.tables[table_name]
            self.assertEqual(table.dialect_options["mysql"]["engine"], "InnoDB")
            self.assertEqual(table.dialect_options["mysql"]["charset"], "utf8mb4")

    def test_request_relationship_graph_and_utc_timestamps(self) -> None:
        org, user, member, request_type, template, version, request = self._fixture()
        initial = RequestStatusHistory(
            id=uuid4(), organization_id=org.id, request_id=request.id,
            sequence_number=1, from_status=None, to_status="DRAFT",
            actor_membership_id=member.id,
        )
        comment = RequestComment(
            id=uuid4(), organization_id=org.id, request_id=request.id,
            author_membership_id=member.id, body="Submitted for reimbursement.",
        )
        attachment = RequestAttachment(
            id=uuid4(), organization_id=org.id, request_id=request.id,
            uploaded_by_membership_id=member.id, storage_key=uuid4().hex,
            original_filename="receipt.pdf", media_type="application/pdf",
            size_bytes=64, sha256_hex="a" * 64,
        )
        self.session.add_all(
            [org, user, member, request_type, template, version, request,
             initial, comment, attachment]
        )
        self.session.commit()
        self.session.expire_all()

        loaded = self.session.get(BusinessRequest, request.id)
        self.assertEqual(loaded.requester.id, member.id)
        self.assertEqual(loaded.template_version.version_number, 1)
        self.assertEqual(loaded.template_version.template.request_type.code, "expense")
        self.assertEqual(loaded.status_history[0].to_status, "DRAFT")
        self.assertEqual(loaded.comments[0].author.id, member.id)
        self.assertEqual(loaded.attachments[0].uploader.id, member.id)
        self.assertEqual(loaded.created_at.utcoffset(), UTC.utcoffset(None))
        self.assertEqual(loaded.attachments[0].scan_status, "QUARANTINED")

    def test_composite_foreign_keys_reject_cross_tenant_request_links(self) -> None:
        org_a, user, member_a, request_type, template, version, _request = self._fixture()
        org_b = Organization(id=uuid4(), name="Other", slug=f"other-{uuid4().hex[:10]}")
        member_b = OrganizationMembership(
            id=uuid4(), organization_id=org_b.id, user_id=user.id, status="active"
        )
        self.session.add_all([org_a, org_b, user, member_a, member_b, request_type, template, version])
        self.session.flush()
        cross_tenant = BusinessRequest(
            id=uuid4(), organization_id=org_a.id, requester_membership_id=member_b.id,
            template_id=template.id, template_version_id=version.id,
            title="Cross tenant", form_data={},
        )
        self.session.add(cross_tenant)
        with self.assertRaises(IntegrityError):
            self.session.flush()
        self.session.rollback()

    def test_template_type_and_version_scope_are_tenant_aware(self) -> None:
        org_a, user, member, request_type, _template, _version, _request = self._fixture()
        org_b = Organization(id=uuid4(), name="Other", slug=f"other-{uuid4().hex[:10]}")
        type_b = RequestType(
            id=uuid4(), organization_id=org_b.id, code="other", name="Other Type"
        )
        self.session.add_all([org_a, org_b, user, member, request_type, type_b])
        self.session.flush()
        invalid_template = RequestTemplate(
            id=uuid4(), organization_id=org_a.id, request_type_id=type_b.id,
            slug="invalid", name="Invalid",
        )
        self.session.add(invalid_template)
        with self.assertRaises(IntegrityError):
            self.session.flush()
        self.session.rollback()

    def test_request_status_and_attachment_state_checks(self) -> None:
        org, user, member, request_type, template, version, _request = self._fixture()
        invalid_request = BusinessRequest(
            id=uuid4(), organization_id=org.id, requester_membership_id=member.id,
            template_id=template.id, template_version_id=version.id,
            title="Bad status", status="INVALID_STATUS", form_data={},
        )
        self.session.add_all([org, user, member, request_type, template, version, invalid_request])
        with self.assertRaises(IntegrityError):
            self.session.flush()
        self.session.rollback()

        org, user, member, request_type, template, version, request = self._fixture()
        invalid_attachment = RequestAttachment(
            id=uuid4(), organization_id=org.id, request_id=request.id,
            uploaded_by_membership_id=member.id, storage_key=uuid4().hex,
            original_filename="unsafe.bin", media_type="application/octet-stream",
            size_bytes=10, sha256_hex="b" * 64, scan_status="AVAILABLE",
        )
        self.session.add_all(
            [org, user, member, request_type, template, version, request, invalid_attachment]
        )
        with self.assertRaises(IntegrityError):
            self.session.flush()
        self.session.rollback()

    def test_approved_and_rejected_are_valid_terminal_request_statuses(self) -> None:
        org, user, member, request_type, template, version, request = self._fixture()
        self.session.add_all([org, user, member, request_type, template, version, request])
        self.session.flush()

        request.status = "APPROVED"
        self.session.flush()
        request.status = "REJECTED"
        self.session.flush()

        self.session.commit()

    def test_published_template_versions_are_immutable_but_drafts_can_publish(self) -> None:
        org, user, member, request_type, template, version, _request = self._fixture()
        self.session.add_all([org, user, member, request_type, template, version])
        self.session.commit()

        stored = self.session.get(RequestTemplateVersion, version.id)
        stored.form_definition = {"type": "object", "properties": {"changed": {"type": "string"}}}
        with self.assertRaises(ImmutablePublishedTemplateVersionError):
            self.session.flush()
        self.session.rollback()

        draft = RequestTemplateVersion(
            id=uuid4(), organization_id=org.id, template_id=template.id,
            version_number=2, definition_version=1, form_definition={"type": "object"},
            status="DRAFT", created_by_membership_id=member.id,
        )
        self.session.add(draft)
        self.session.commit()
        draft.status = "PUBLISHED"
        draft.published_at = datetime.now(UTC)
        self.session.flush()
        self.assertEqual(draft.status, "PUBLISHED")

    def test_central_audit_writer_preserves_allowlist_and_append_only_guard(self) -> None:
        org, user, *_ = self._fixture()
        self.session.add_all([org, user])
        self.session.flush()
        write_audit_event(
            self.session, user, org.id, "request.created", "business_request", uuid4(),
            {"status": "DRAFT"},
        )
        self.session.commit()
        stored = self.session.scalar(select(AuditEvent))
        self.assertIn("status", stored.metadata_json)
        self.assertEqual(
            ALLOWED_AUDIT_METADATA,
            frozenset({
                "previous_owner_membership_id", "department_id", "role_id", "status", "request_id"
            }),
        )
        write_audit_event(
            self.session,
            user,
            org.id,
            "business_request.comment_created",
            "request_comment",
            uuid4(),
            {"request_id": str(uuid4())},
        )
        with self.assertRaises(ValueError):
            write_audit_event(
                self.session, user, org.id, "request.created", "business_request",
                uuid4(), {"form_data": "sensitive"},
            )
        stored.metadata_json = '{"status":"SUBMITTED"}'
        with self.assertRaises(ImmutableAuditEventError):
            self.session.flush()

    def test_owner_backfill_is_scoped_and_idempotent(self) -> None:
        org_a = Organization(id=uuid4(), name="Owner A", slug=f"oa-{uuid4().hex[:10]}")
        org_b = Organization(id=uuid4(), name="Owner B", slug=f"ob-{uuid4().hex[:10]}")
        owner_a = Role(id=uuid4(), organization_id=org_a.id, name="Owner", is_system=True)
        custom_b = Role(id=uuid4(), organization_id=org_b.id, name="Custom", is_system=False)
        self.session.add_all([org_a, org_b, owner_a, custom_b])
        self.session.commit()

        added = backfill_owner_request_permissions(self.session, organization_id=org_a.id)
        self.session.commit()
        self.assertEqual(added, len(REQUEST_PERMISSION_DEFINITIONS))
        self.assertEqual(backfill_owner_request_permissions(self.session, organization_id=org_a.id), 0)
        self.session.commit()
        owner_codes = set(self.session.scalars(select(Permission.code).join(Role.permissions).where(Role.id == owner_a.id)))
        custom_codes = set(self.session.scalars(select(Permission.code).join(Role.permissions).where(Role.id == custom_b.id)))
        self.assertTrue({code for code, _ in REQUEST_PERMISSION_DEFINITIONS}.issubset(owner_codes))
        self.assertFalse(custom_codes)

    def test_future_owner_provisioning_grants_request_permissions(self) -> None:
        user = User(
            id=uuid4(), email=f"owner-{uuid4().hex}@example.test", display_name="Owner",
            password_hash="$argon2id$test-only",
        )
        self.session.add(user)
        self.session.flush()
        org, _membership = provision_organization(
            self.session, owner=user, name="Future Owner Co",
            company_email=f"{uuid4().hex}@example.test", company_phone=None,
            website=None, registration_mode="self_service",
        )
        owner_role = self.session.scalar(
            select(Role).where(Role.organization_id == org.id, Role.name == "Owner")
        )
        grants = {permission.code for permission in owner_role.permissions}
        self.assertTrue({code for code, _ in REQUEST_PERMISSION_DEFINITIONS}.issubset(grants))
        self.assertTrue({code for code, _ in OWNER_PERMISSION_DEFINITIONS}.issubset(grants))
        self.assertIn("approvals.approve.department", grants)
        self.assertIn("approvals.approve.finance", grants)

    def test_owner_approval_backfill_is_scoped_and_idempotent(self) -> None:
        org_a = Organization(id=uuid4(), name="Approval A", slug=f"aa-{uuid4().hex[:10]}")
        org_b = Organization(id=uuid4(), name="Approval B", slug=f"ab-{uuid4().hex[:10]}")
        owner_a = Role(id=uuid4(), organization_id=org_a.id, name="Owner", is_system=True)
        owner_b = Role(id=uuid4(), organization_id=org_b.id, name="Owner", is_system=True)
        self.session.add_all([org_a, org_b, owner_a, owner_b])
        self.session.commit()

        added = backfill_owner_approval_permissions(self.session, organization_id=org_a.id)
        self.session.commit()
        self.assertEqual(added, len(APPROVAL_PERMISSION_DEFINITIONS))
        self.assertEqual(
            backfill_owner_approval_permissions(self.session, organization_id=org_a.id),
            0,
        )
        self.session.commit()

        owner_a_codes = set(
            self.session.scalars(
                select(Permission.code).join(Role.permissions).where(Role.id == owner_a.id)
            )
        )
        owner_b_codes = set(
            self.session.scalars(
                select(Permission.code).join(Role.permissions).where(Role.id == owner_b.id)
            )
        )
        self.assertTrue(
            {code for code, _ in APPROVAL_PERMISSION_DEFINITIONS}.issubset(owner_a_codes)
        )
        self.assertFalse(owner_b_codes)


if __name__ == "__main__":
    unittest.main()
