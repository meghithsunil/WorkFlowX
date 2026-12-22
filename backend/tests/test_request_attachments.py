"""Secure attachment API tests using isolated SQLite and temporary private storage."""

from __future__ import annotations

import io
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import settings
from app.core.rate_limit import limiter
from app.database.base import Base
from app.database.connection import get_db
from app.main import app
from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.identity.models import User
from app.modules.organizations.models import (
    AuditEvent,
    Department,
    DepartmentMembership,
    Organization,
    OrganizationMembership,
)
from app.modules.requests.attachment_scanner import (
    AttachmentScannerError,
    DisabledAttachmentScanner,
    ScanVerdict,
)
from app.modules.requests.attachment_storage import (
    AttachmentStorageError,
    PrivateLocalAttachmentStorage,
)
from app.modules.requests.attachments import get_attachment_scanner, get_attachment_storage
from app.modules.requests.attachment_reconciliation import reconcile_unreferenced_files
from app.modules.requests.models import BusinessRequest, RequestAttachment


class StaticScanner:
    def __init__(self, verdict: ScanVerdict | None = None, *, fail: bool = False) -> None:
        self.verdict = verdict
        self.fail = fail

    def scan(self, path: Path) -> ScanVerdict:
        if self.fail:
            raise AttachmentScannerError("private scanner failure")
        if path.read_bytes().startswith(b"%PDF-"):
            return self.verdict or ScanVerdict.CLEAN
        return ScanVerdict.INFECTED


class FailingStorage:
    def stage_upload(self, source, *, max_bytes):
        raise AttachmentStorageError("private path detail")

    def finalize(self, staged, storage_key):
        raise AssertionError("finalize must not run")

    def discard(self, staged):
        return None

    def delete(self, storage_key):
        return None

    def open(self, storage_key):
        raise AttachmentStorageError("private path detail")


class FailingFinalizeStorage(PrivateLocalAttachmentStorage):
    def finalize(self, staged, storage_key):
        raise AttachmentStorageError("private finalize path detail")


class InterruptedStream:
    def __init__(self) -> None:
        self.calls = 0

    def read(self, _size: int = -1) -> bytes:
        self.calls += 1
        if self.calls == 1:
            return b"%PDF-1.7"
        raise OSError("stream interrupted with private details")


class RequestAttachmentAPITests(unittest.TestCase):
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

        self.private_directory = tempfile.TemporaryDirectory()
        self.storage = PrivateLocalAttachmentStorage(Path(self.private_directory.name) / "private")
        self.scanner = StaticScanner()
        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_attachment_storage] = lambda: self.storage
        app.dependency_overrides[get_attachment_scanner] = lambda: self.scanner
        self.client = TestClient(app)
        self.client.__enter__()
        self.owner = self.create_user("attachment-owner@example.com")
        response = self.client.post(
            "/api/v1/organizations",
            json={"name": "Attachment Co", "company_email": "attachment@example.com"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.organization_id = UUID(response.json()["id"])
        with Session(self.engine) as db:
            organization = db.get(Organization, self.organization_id)
            organization.status = "active"
            organization.is_active = True
            db.commit()
        self.request_id = self.create_request()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self.previous_overrides)
        self.private_directory.cleanup()
        self.engine.dispose()

    def create_user(self, email: str) -> dict[str, str]:
        response = self.client.post(
            "/api/v1/auth/register",
            json={"name": email.split("@")[0], "email": email, "password": "attachment-test-secure-password"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        user_id = response.json()["id"]
        response = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "attachment-test-secure-password"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return {"id": user_id, "token": response.json()["access_token"]}

    def auth(self, user: dict[str, str], organization_id: UUID | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {user['token']}"}
        org_id = organization_id or getattr(self, "organization_id", None)
        if org_id:
            headers["X-Organization-ID"] = str(org_id)
        return headers

    def create_request(self) -> UUID:
        response = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": "receipts", "name": "Receipts"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        request_type_id = response.json()["id"]
        response = self.client.post(
            f"/api/v1/organization/request-types/{request_type_id}/templates",
            json={"request_type_id": request_type_id, "slug": "receipt", "name": "Receipt"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        template_id = response.json()["id"]
        response = self.client.post(
            f"/api/v1/organization/request-templates/{template_id}/versions",
            json={"form_definition": {"fields": [{"id": "reason", "label": "Reason", "type": "text", "required": True}]}},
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
        response = self.client.post(
            "/api/v1/organization/requests",
            json={
                "template_version_id": version_id,
                "title": "Receipt request",
                "form_data": {"reason": "Business travel"},
            },
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 201, response.text)
        return UUID(response.json()["id"])

    def create_file_request(self, field: dict) -> UUID:
        suffix = uuid4().hex[:10]
        type_response = self.client.post(
            "/api/v1/organization/request-types",
            json={"code": f"file-proof-{suffix}", "name": f"File Proof {suffix}"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(type_response.status_code, 201, type_response.text)
        type_id = type_response.json()["id"]
        template_response = self.client.post(
            f"/api/v1/organization/request-types/{type_id}/templates",
            json={"request_type_id": type_id, "slug": f"proof-{suffix}", "name": f"Proof Request {suffix}"},
            headers=self.auth(self.owner),
        )
        self.assertEqual(template_response.status_code, 201, template_response.text)
        template_id = template_response.json()["id"]
        draft = self.client.post(
            f"/api/v1/organization/request-templates/{template_id}/versions",
            json={"form_definition": {"fields": [field]}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(draft.status_code, 201, draft.text)
        version_id = draft.json()["id"]
        published = self.client.post(
            f"/api/v1/organization/request-templates/{template_id}/versions/{version_id}/publish",
            json={},
            headers=self.auth(self.owner),
        )
        self.assertEqual(published.status_code, 200, published.text)
        created = self.client.post(
            "/api/v1/organization/requests",
            json={"template_version_id": version_id, "title": "File request", "form_data": {}},
            headers=self.auth(self.owner),
        )
        self.assertEqual(created.status_code, 201, created.text)
        return UUID(created.json()["id"])

    def upload_for(self, request_id: UUID, filename: str = "proof.pdf", data: bytes = b"%PDF-1.7\nproof"):
        return self.client.post(
            f"/api/v1/organization/requests/{request_id}/attachments",
            files={"file": (filename, data, "application/pdf")},
            headers=self.auth(self.owner),
        )

    def update_file_references(self, request_id: UUID, form_data: dict):
        return self.client.patch(
            f"/api/v1/organization/requests/{request_id}",
            json={"form_data": form_data},
            headers=self.auth(self.owner),
        )

    def upload(self, *, filename: str = "receipt.pdf", data: bytes = b"%PDF-1.7\nexample", mime: str = "application/pdf"):
        return self.client.post(
            f"/api/v1/organization/requests/{self.request_id}/attachments",
            files={"file": (filename, data, mime)},
            headers=self.auth(self.owner),
        )

    def add_reader(self, email: str, permission_codes: list[str], *, department_id: UUID | None = None) -> dict[str, str]:
        user = self.create_user(email)
        with Session(self.engine) as db:
            member = OrganizationMembership(
                organization_id=self.organization_id,
                user_id=UUID(user["id"]),
                status="active",
            )
            role = Role(organization_id=self.organization_id, name=f"attachment-reader-{email.split('@')[0]}")
            role.permissions = list(
                db.scalars(select(Permission).where(Permission.code.in_(permission_codes))).all()
            )
            self.assertEqual({permission.code for permission in role.permissions}, set(permission_codes))
            db.add_all([member, role])
            db.flush()
            db.add(MembershipRole(
                organization_id=self.organization_id,
                membership_id=member.id,
                role_id=role.id,
            ))
            if department_id:
                db.add(DepartmentMembership(
                    organization_id=self.organization_id,
                    membership_id=member.id,
                    department_id=department_id,
                ))
            db.commit()
        return user

    def download_path(self, attachment_id: str) -> str:
        return f"/api/v1/organization/requests/{self.request_id}/attachments/{attachment_id}"

    def test_upload_uses_signature_not_client_mime_or_extension_and_safe_download_headers(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        response = self.upload(filename="receipt.png", data=b"%PDF-1.7\ncontent", mime="image/png")
        self.assertEqual(response.status_code, 201, response.text)
        metadata = response.json()
        self.assertEqual(metadata["media_type"], "application/pdf")
        self.assertEqual(metadata["scan_status"], "CLEAN")
        self.assertNotIn("storage_key", metadata)
        self.assertNotIn("sha256_hex", metadata)
        downloaded = self.client.get(self.download_path(metadata["id"]), headers=self.auth(self.owner))
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded.content, b"%PDF-1.7\ncontent")
        self.assertEqual(downloaded.headers["x-content-type-options"], "nosniff")
        self.assertEqual(downloaded.headers["cache-control"], "private, no-store")
        self.assertTrue(downloaded.headers["content-disposition"].endswith(".pdf\""))
        self.assertNotIn("receipt.png", downloaded.headers["content-disposition"])

    def test_disabled_scanner_keeps_quarantine_and_scan_failures_never_download(self) -> None:
        self.scanner = DisabledAttachmentScanner()
        quarantined = self.upload()
        self.assertEqual(quarantined.status_code, 201, quarantined.text)
        self.assertEqual(quarantined.json()["scan_status"], "QUARANTINED")
        unavailable = self.client.get(
            self.download_path(quarantined.json()["id"]), headers=self.auth(self.owner)
        )
        self.assertEqual(unavailable.status_code, 409)

        self.scanner = StaticScanner(fail=True)
        failed = self.upload(filename="failed.pdf")
        self.assertEqual(failed.status_code, 201, failed.text)
        self.assertEqual(failed.json()["scan_status"], "SCAN_FAILED")
        self.assertEqual(
            self.client.get(self.download_path(failed.json()["id"]), headers=self.auth(self.owner)).status_code,
            409,
        )

        self.scanner = StaticScanner(ScanVerdict.INFECTED)
        rejected = self.upload(filename="infected.pdf")
        self.assertEqual(rejected.json()["scan_status"], "REJECTED")
        self.assertEqual(
            self.client.get(self.download_path(rejected.json()["id"]), headers=self.auth(self.owner)).status_code,
            409,
        )

    def test_size_invalid_signature_and_suspicious_filenames_are_rejected(self) -> None:
        with patch.object(settings, "attachment_max_size_bytes", 1024):
            too_large = self.upload(data=b"%PDF-1.7" + b"a" * 1024)
            oversized_multipart = self.upload(data=b"%PDF-1.7" + b"a" * (200 * 1024))
        self.assertEqual(too_large.status_code, 413)
        self.assertEqual(oversized_multipart.status_code, 413)
        invalid = self.upload(filename="bad.pdf", data=b"not really a pdf")
        self.assertEqual(invalid.status_code, 415)
        traversal = self.upload(filename="..\\..\\outside.pdf")
        self.assertEqual(traversal.status_code, 422)
        self.assertEqual(list((self.storage.root / ".staging").glob("*")), [])

    def test_only_request_owner_can_upload_and_inactive_membership_cannot_download(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        uploaded = self.upload()
        worker = self.create_user("attachment-unrelated@example.com")
        with Session(self.engine) as db:
            membership = OrganizationMembership(
                organization_id=self.organization_id,
                user_id=UUID(worker["id"]),
                status="active",
            )
            db.add(membership)
            db.commit()
        denied_upload = self.client.post(
            f"/api/v1/organization/requests/{self.request_id}/attachments",
            files={"file": ("x.pdf", b"%PDF-1.7\nx", "application/pdf")},
            headers=self.auth(worker),
        )
        self.assertEqual(denied_upload.status_code, 404)
        self.assertEqual(
            self.client.get(self.download_path(uploaded.json()["id"]), headers=self.auth(worker)).status_code,
            404,
        )
        with Session(self.engine) as db:
            member = db.scalar(select(OrganizationMembership).where(
                OrganizationMembership.organization_id == self.organization_id,
                OrganizationMembership.user_id == UUID(worker["id"]),
            ))
            member.status = "inactive"
            db.commit()
        self.assertEqual(
            self.client.get(self.download_path(uploaded.json()["id"]), headers=self.auth(worker)).status_code,
            404,
        )

    def test_attachment_download_uses_explicit_all_and_department_permissions(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        uploaded = self.upload()
        read_only = self.add_reader("attachment-read-only@example.com", ["requests.read.all"])
        self.assertEqual(
            self.client.get(self.download_path(uploaded.json()["id"]), headers=self.auth(read_only)).status_code,
            404,
        )
        org_reader = self.add_reader(
            "attachment-org-reader@example.com",
            ["requests.attachments.read.all"],
        )
        self.assertEqual(
            self.client.get(self.download_path(uploaded.json()["id"]), headers=self.auth(org_reader)).status_code,
            200,
        )

        department_id = UUID("8f201ae1-6478-47fc-a064-a29e02d9c199")
        with Session(self.engine) as db:
            db.add(Department(
                id=department_id,
                organization_id=self.organization_id,
                name="Attachment Department",
                is_active=True,
            ))
            db.get(BusinessRequest, self.request_id).department_id = department_id
            db.commit()
        manager = self.add_reader(
            "attachment-dept-reader@example.com",
            ["requests.attachments.read.department"],
            department_id=department_id,
        )
        self.assertEqual(
            self.client.get(self.download_path(uploaded.json()["id"]), headers=self.auth(manager)).status_code,
            200,
        )
        with Session(self.engine) as db:
            manager_member = db.scalar(select(OrganizationMembership).where(
                OrganizationMembership.organization_id == self.organization_id,
                OrganizationMembership.user_id == UUID(manager["id"]),
            ))
            db.delete(manager_member.department_assignments[0])
            db.commit()
        self.assertEqual(
            self.client.get(self.download_path(uploaded.json()["id"]), headers=self.auth(manager)).status_code,
            404,
        )

    def test_cross_tenant_download_and_terminal_upload_are_denied(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        uploaded = self.upload()
        other_org = UUID("8ed9096b-a0d4-4b20-9d56-c6a959e9dd20")
        with Session(self.engine) as db:
            db.add(Organization(
                id=other_org, name="Other Attachment Tenant", slug="other-attachment-tenant",
                status="active", is_active=True,
            ))
            db.flush()
            db.add(OrganizationMembership(
                organization_id=other_org, user_id=UUID(self.owner["id"]), status="active"
            ))
            db.commit()
        self.assertEqual(
            self.client.get(self.download_path(uploaded.json()["id"]), headers=self.auth(self.owner, other_org)).status_code,
            404,
        )
        self.client.post(f"/api/v1/organization/requests/{self.request_id}/submit", headers=self.auth(self.owner))
        allowed_submitted = self.upload(filename="submitted.pdf")
        self.assertEqual(allowed_submitted.status_code, 201, allowed_submitted.text)
        self.client.post(f"/api/v1/organization/requests/{self.request_id}/withdraw", headers=self.auth(self.owner))
        terminal = self.upload(filename="terminal.pdf")
        self.assertEqual(terminal.status_code, 409)

    def test_storage_failures_and_interrupted_streams_clean_staging(self) -> None:
        broken_storage = FailingStorage()
        app.dependency_overrides[get_attachment_storage] = lambda: broken_storage
        response = self.client.post(
            f"/api/v1/organization/requests/{self.request_id}/attachments",
            files={"file": ("x.pdf", b"%PDF-1.7\ncontent", "application/pdf")},
            headers=self.auth(self.owner),
        )
        self.assertEqual(response.status_code, 503)
        app.dependency_overrides[get_attachment_storage] = lambda: self.storage

        with self.assertRaises(AttachmentStorageError):
            self.storage.stage_upload(InterruptedStream(), max_bytes=1024)
        self.assertEqual(list((self.storage.root / ".staging").glob("*")), [])

    def test_failed_metadata_commit_removes_finalized_private_file(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        with patch("app.modules.requests.attachments.write_audit_event", side_effect=RuntimeError("secret body marker")):
            response = self.upload()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(list(self.storage.root.glob("*.pdf")), [])
        with Session(self.engine) as db:
            self.assertEqual(
                db.scalar(select(RequestAttachment.id).where(RequestAttachment.request_id == self.request_id)),
                None,
            )

    def test_audit_metadata_contains_ids_and_scan_state_but_not_filename_or_content(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        response = self.upload(filename="payroll.pdf", data=b"%PDF-1.7\nunique-sensitive-file-content")
        self.assertEqual(response.status_code, 201, response.text)
        with Session(self.engine) as db:
            events = db.scalars(select(AuditEvent).where(
                AuditEvent.entity_type == "request_attachment",
                AuditEvent.entity_id == response.json()["id"],
            ).order_by(AuditEvent.created_at)).all()
            self.assertEqual(len(events), 2)
            self.assertEqual(
                [json_load(event.metadata_json)["status"] for event in events],
                ["QUARANTINED", "CLEAN"],
            )
            for event in events:
                self.assertEqual(
                    set(json_load(event.metadata_json)), {"request_id", "status"}
                )
                self.assertNotIn("payroll.pdf", event.metadata_json)
                self.assertNotIn("unique-sensitive-file-content", event.metadata_json)

    def test_clean_attachment_satisfies_file_field_and_submission_revalidates_it(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        request_id = self.create_file_request({
            "id": "proof", "label": "Proof", "type": "file", "required": True,
            "allowed_mime_types": ["application/pdf"],
        })
        uploaded = self.upload_for(request_id)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        attachment_id = uploaded.json()["id"]
        updated = self.update_file_references(request_id, {"proof": attachment_id})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["form_data"]["proof"], attachment_id)

        with Session(self.engine) as db:
            attachment = db.get(RequestAttachment, UUID(attachment_id))
            attachment.scan_status = "QUARANTINED"
            db.commit()
        submitted = self.client.post(
            f"/api/v1/organization/requests/{request_id}/submit", headers=self.auth(self.owner)
        )
        self.assertEqual(submitted.status_code, 422)
        self.assertEqual(submitted.json()["detail"], "One or more attachments are unavailable for this request.")
        with Session(self.engine) as db:
            attachment = db.get(RequestAttachment, UUID(attachment_id))
            attachment.scan_status = "CLEAN"
            attachment.deleted_at = datetime.now(timezone.utc)
            db.commit()
        deleted_reference = self.update_file_references(request_id, {"proof": attachment_id})
        self.assertEqual(deleted_reference.status_code, 422)

    def test_quarantined_attachment_cannot_be_added_to_file_field(self) -> None:
        self.scanner = DisabledAttachmentScanner()
        request_id = self.create_file_request({
            "id": "proof", "label": "Proof", "type": "file", "required": True,
        })
        uploaded = self.upload_for(request_id)
        self.assertEqual(uploaded.json()["scan_status"], "QUARANTINED")
        update = self.update_file_references(request_id, {"proof": uploaded.json()["id"]})
        self.assertEqual(update.status_code, 422)

    def test_file_field_mime_and_maximum_count_are_enforced(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        mime_request = self.create_file_request({
            "id": "proof", "label": "PNG proof", "type": "file", "required": True,
            "allowed_mime_types": ["image/png"],
        })
        pdf = self.upload_for(mime_request)
        rejected_mime = self.update_file_references(mime_request, {"proof": pdf.json()["id"]})
        self.assertEqual(rejected_mime.status_code, 422)

        count_request = self.create_file_request({
            "id": "proofs", "label": "One proof", "type": "file", "multiple": True,
            "required": True, "max_items": 1,
        })
        first = self.upload_for(count_request, "one.pdf")
        second = self.upload_for(count_request, "two.pdf")
        too_many = self.update_file_references(
            count_request, {"proofs": [first.json()["id"], second.json()["id"]]}
        )
        self.assertEqual(too_many.status_code, 422)

    def test_attachment_from_another_request_or_tenant_cannot_be_reused(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        definition = {"id": "proof", "label": "Proof", "type": "file", "required": True}
        first_request = self.create_file_request(definition)
        same_tenant_other_request = self.create_file_request(definition)
        first_upload = self.upload_for(first_request)
        cross_request = self.update_file_references(
            same_tenant_other_request, {"proof": first_upload.json()["id"]}
        )
        self.assertEqual(cross_request.status_code, 422)

        original_organization = self.organization_id
        organization_response = self.client.post(
            "/api/v1/organizations",
            json={"name": "Second Attachment Tenant", "company_email": "second-attachment@example.com"},
            headers=self.auth(self.owner, original_organization),
        )
        self.assertEqual(organization_response.status_code, 201, organization_response.text)
        second_organization = UUID(organization_response.json()["id"])
        with Session(self.engine) as db:
            organization = db.get(Organization, second_organization)
            organization.status = "active"
            organization.is_active = True
            db.commit()
        self.organization_id = second_organization
        foreign_request = self.create_file_request(definition)
        foreign_upload = self.upload_for(foreign_request)
        self.organization_id = original_organization
        cross_tenant = self.update_file_references(first_request, {"proof": foreign_upload.json()["id"]})
        self.assertEqual(cross_tenant.status_code, 422)

    def test_upload_versus_submit_race_never_submits_without_clean_reference(self) -> None:
        started = threading.Event()
        release = threading.Event()

        class BlockingScanner(StaticScanner):
            def scan(inner_self, path: Path) -> ScanVerdict:
                started.set()
                if not release.wait(timeout=5):
                    raise AttachmentScannerError("test scan timeout")
                return ScanVerdict.CLEAN

        self.scanner = BlockingScanner()
        request_id = self.create_file_request({
            "id": "proof", "label": "Proof", "type": "file", "required": True,
        })
        with ThreadPoolExecutor(max_workers=1) as executor:
            upload_future = executor.submit(self.upload_for, request_id)
            self.assertTrue(started.wait(timeout=5))
            during_upload = self.client.post(
                f"/api/v1/organization/requests/{request_id}/submit", headers=self.auth(self.owner)
            )
            release.set()
            upload_response = upload_future.result(timeout=10)
        self.assertEqual(during_upload.status_code, 422)
        self.assertEqual(upload_response.status_code, 201, upload_response.text)
        attachment_id = upload_response.json()["id"]
        self.assertEqual(
            self.update_file_references(request_id, {"proof": attachment_id}).status_code,
            200,
        )
        final_submit = self.client.post(
            f"/api/v1/organization/requests/{request_id}/submit", headers=self.auth(self.owner)
        )
        self.assertEqual(final_submit.status_code, 200, final_submit.text)

    def test_second_database_commit_failure_leaves_referenced_blob_quarantined(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        request_id = self.create_file_request({
            "id": "proof", "label": "Proof", "type": "file", "required": False,
        })
        original_commit = Session.commit
        calls = 0

        def fail_scan_state_commit(session):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("injected database commit failure")
            return original_commit(session)

        with patch.object(Session, "commit", fail_scan_state_commit):
            response = self.upload_for(request_id)
        self.assertEqual(response.status_code, 503)
        with Session(self.engine) as db:
            attachment = db.scalar(select(RequestAttachment).where(RequestAttachment.request_id == request_id))
            self.assertIsNotNone(attachment)
            self.assertEqual(attachment.scan_status, "QUARANTINED")
            self.assertTrue((self.storage.root / attachment.storage_key).is_file())
        self.assertEqual(
            self.client.get(
                f"/api/v1/organization/requests/{request_id}/attachments/{attachment.id}",
                headers=self.auth(self.owner),
            ).status_code,
            409,
        )

    def test_finalization_failure_keeps_only_unavailable_database_reservation(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        request_id = self.create_file_request({
            "id": "proof", "label": "Proof", "type": "file", "required": False,
        })
        failing_storage = FailingFinalizeStorage(self.storage.root)
        app.dependency_overrides[get_attachment_storage] = lambda: failing_storage
        response = self.upload_for(request_id)
        app.dependency_overrides[get_attachment_storage] = lambda: self.storage
        self.assertEqual(response.status_code, 503)
        with Session(self.engine) as db:
            attachment = db.scalar(
                select(RequestAttachment).where(RequestAttachment.request_id == request_id)
            )
            self.assertIsNotNone(attachment)
            self.assertEqual(attachment.scan_status, "SCAN_FAILED")
            self.assertFalse((self.storage.root / attachment.storage_key).exists())

    def test_reconciliation_checks_database_references_before_deleting_old_files(self) -> None:
        self.scanner = StaticScanner(ScanVerdict.CLEAN)
        uploaded = self.upload(filename="referenced.pdf")
        referenced_key = None
        with Session(self.engine) as db:
            referenced_key = db.get(RequestAttachment, UUID(uploaded.json()["id"])).storage_key
        orphan_key = "f" * 32 + ".pdf"
        orphan_path = self.storage.root / orphan_key
        orphan_path.write_bytes(b"%PDF-1.7\norphan")
        old_timestamp = (datetime.now(timezone.utc) - timedelta(days=2)).timestamp()
        os.utime(orphan_path, (old_timestamp, old_timestamp))
        referenced_path = self.storage.root / referenced_key
        os.utime(referenced_path, (old_timestamp, old_timestamp))

        session_factory = lambda: Session(self.engine)
        now = datetime.now(timezone.utc)
        dry_run = reconcile_unreferenced_files(session_factory, self.storage, now=now)
        self.assertEqual(dry_run.candidate_keys, (orphan_key,))
        self.assertEqual(dry_run.deleted_keys, ())
        deleted = reconcile_unreferenced_files(
            session_factory, self.storage, now=now, delete_unreferenced=True
        )
        self.assertEqual(deleted.deleted_keys, (orphan_key,))
        self.assertFalse(orphan_path.exists())
        self.assertTrue(referenced_path.exists())


def json_load(value: str) -> dict:
    import json

    return json.loads(value)


if __name__ == "__main__":
    unittest.main()
