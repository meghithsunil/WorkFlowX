"""Secure request attachment upload, quarantine, and authorized download service."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import BinaryIO
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.modules.audit.service import write_audit_event
from app.modules.identity.models import User
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.attachment_scanner import (
    AttachmentScanner,
    AttachmentScannerError,
    DisabledAttachmentScanner,
    ScanVerdict,
    build_attachment_scanner,
)
from app.modules.requests.attachment_storage import (
    AttachmentStorage,
    AttachmentStorageError,
    AttachmentTooLargeError,
    PrivateLocalAttachmentStorage,
    StagedAttachment,
)
from app.modules.requests.models import BusinessRequest, RequestAttachment
from app.modules.requests.visibility import (
    RequestVisibilityError,
    get_visible_request,
)

UPLOADABLE_STATUSES = frozenset({"DRAFT", "SUBMITTED"})
_TYPE_SIGNATURES = (
    (b"%PDF-", "application/pdf", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png", "png"),
    (b"\xff\xd8\xff", "image/jpeg", "jpg"),
)
_SAFE_STORAGE_KEY = re.compile(r"^[a-f0-9]{32}\.(?:pdf|png|jpg)$")


class RequestAttachmentError(Exception):
    """Expected attachment error safe for API responses."""

    def __init__(self, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class AttachmentDownload:
    attachment: RequestAttachment
    file_object: BinaryIO


def get_attachment_storage() -> AttachmentStorage:
    return PrivateLocalAttachmentStorage(settings.attachment_storage_root)


def get_attachment_scanner() -> AttachmentScanner:
    return build_attachment_scanner(settings)


def validate_original_filename(filename: str | None) -> str:
    """Reject path-like and control-character names; never use the name as a path."""
    if not filename or len(filename) > 255 or filename != filename.strip():
        raise RequestAttachmentError("Invalid attachment filename.", status_code=422)
    if any(char in filename for char in ("/", "\\", "\x00")):
        raise RequestAttachmentError("Invalid attachment filename.", status_code=422)
    if any(unicodedata.category(char) in {"Cc", "Cf"} for char in filename):
        raise RequestAttachmentError("Invalid attachment filename.", status_code=422)
    if (
        filename.startswith(".")
        or ".." in filename
        or ":" in filename
        or PureWindowsPath(filename).drive
        or filename in {".", ".."}
    ):
        raise RequestAttachmentError("Invalid attachment filename.", status_code=422)
    return unicodedata.normalize("NFC", filename)


def detect_media_type(prefix: bytes) -> tuple[str, str]:
    for signature, media_type, extension in _TYPE_SIGNATURES:
        if prefix.startswith(signature):
            return media_type, extension
    raise RequestAttachmentError("Unsupported or invalid file content.", status_code=415)


def _scan_status(
    scanner: AttachmentScanner, staged: StagedAttachment
) -> str:
    if isinstance(scanner, DisabledAttachmentScanner):
        return "QUARANTINED"
    try:
        verdict = scanner.scan(staged.temporary_path)
    except AttachmentScannerError:
        return "SCAN_FAILED"
    except Exception:
        # Scanner integration errors fail closed and are not reflected to callers.
        return "SCAN_FAILED"
    if verdict == ScanVerdict.CLEAN:
        return "CLEAN"
    if verdict == ScanVerdict.INFECTED:
        return "REJECTED"
    return "SCAN_FAILED"


def upload_request_attachment(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    request_id: UUID,
    source: BinaryIO,
    original_filename: str | None,
    storage: AttachmentStorage,
    scanner: AttachmentScanner,
) -> RequestAttachment:
    if (
        membership.organization_id != organization.id
        or membership.user_id != actor.id
        or membership.status != "active"
    ):
        raise RequestAttachmentError("Active organization membership is required.", status_code=403)
    filename = validate_original_filename(original_filename)

    request = db.scalar(
        select(BusinessRequest)
        .where(
            BusinessRequest.organization_id == organization.id,
            BusinessRequest.requester_membership_id == membership.id,
            BusinessRequest.id == request_id,
        )
    )
    if request is None:
        raise RequestAttachmentError("Request not found.", status_code=404)
    if request.status not in UPLOADABLE_STATUSES:
        raise RequestAttachmentError("Attachments are closed for this request.")
    # Do not hold database locks while receiving or scanning a potentially large
    # file. Recheck and lock the membership/request immediately before persisting.
    db.rollback()

    try:
        staged = storage.stage_upload(source, max_bytes=settings.attachment_max_size_bytes)
    except AttachmentTooLargeError:
        raise RequestAttachmentError("Attachment exceeds the configured size limit.", status_code=413) from None
    except AttachmentStorageError:
        raise RequestAttachmentError("Attachment storage is unavailable.", status_code=503) from None

    reservation_id: UUID | None = None
    try:
        media_type, extension = detect_media_type(staged.signature_prefix)
        key = f"{uuid4().hex}.{extension}"
        scan_status = _scan_status(scanner, staged)
        current_organization = db.scalar(
            select(Organization)
            .where(
                Organization.id == organization.id,
                Organization.status == "active",
                Organization.is_active.is_(True),
            )
            .with_for_update()
        )
        if current_organization is None:
            raise RequestAttachmentError("Organization is not active.", status_code=403)
        active_membership = db.scalar(
            select(OrganizationMembership.id)
            .where(
                OrganizationMembership.organization_id == organization.id,
                OrganizationMembership.id == membership.id,
                OrganizationMembership.status == "active",
            )
            .with_for_update()
        )
        if active_membership is None:
            raise RequestAttachmentError("Active organization membership is required.", status_code=403)
        request = db.scalar(
            select(BusinessRequest)
            .where(
                BusinessRequest.organization_id == organization.id,
                BusinessRequest.requester_membership_id == membership.id,
                BusinessRequest.id == request_id,
            )
            .with_for_update()
        )
        if request is None:
            raise RequestAttachmentError("Request not found.", status_code=404)
        if request.status not in UPLOADABLE_STATUSES:
            raise RequestAttachmentError("Attachments are closed for this request.")

        attachment = RequestAttachment(
            organization_id=organization.id,
            request_id=request.id,
            uploaded_by_membership_id=membership.id,
            storage_key=key,
            original_filename=filename,
            media_type=media_type,
            size_bytes=staged.size_bytes,
            sha256_hex=staged.sha256_hex,
            # Reserve the generated key in the database before finalizing the
            # blob. A process crash can then leave a quarantined reference, but
            # cannot leave an unreferenced finalized file.
            scan_status="QUARANTINED",
        )
        db.add(attachment)
        db.flush()
        reservation_id = attachment.id
        write_audit_event(
            db,
            actor,
            organization.id,
            "business_request.attachment_uploaded",
            "request_attachment",
            attachment.id,
            {"request_id": str(request.id), "status": "QUARANTINED"},
        )
        db.commit()

        if scan_status == "REJECTED":
            attachment.scan_status = "REJECTED"
            write_audit_event(
                db, actor, organization.id, "business_request.attachment_scan_completed",
                "request_attachment", attachment.id,
                {"request_id": str(request.id), "status": "REJECTED"},
            )
            db.commit()
            return attachment

        try:
            storage.finalize(staged, key)
        except AttachmentStorageError:
            db.rollback()
            failed_attachment = db.get(RequestAttachment, reservation_id)
            if failed_attachment is not None:
                failed_attachment.scan_status = "SCAN_FAILED"
                write_audit_event(
                    db, actor, organization.id, "business_request.attachment_scan_completed",
                    "request_attachment", failed_attachment.id,
                    {"request_id": str(request.id), "status": "SCAN_FAILED"},
                )
                try:
                    db.commit()
                except Exception:
                    db.rollback()
            raise RequestAttachmentError(
                "Attachment storage is unavailable.", status_code=503
            ) from None

        attachment = db.get(RequestAttachment, reservation_id)
        if attachment is None:
            # The durable reservation should not disappear; leave the finalized
            # file in place so reconciliation can see its database reference.
            raise RequestAttachmentError("Attachment could not be saved.", status_code=503)
        attachment.scan_status = scan_status
        write_audit_event(
            db,
            actor,
            organization.id,
            "business_request.attachment_scan_completed",
            "request_attachment",
            attachment.id,
            {"request_id": str(request.id), "status": scan_status},
        )
        try:
            db.commit()
        except Exception:
            # Reservation remains committed as QUARANTINED after rollback; the
            # finalized file remains referenced and unavailable for download.
            db.rollback()
            raise RequestAttachmentError("Attachment scan state could not be saved.", status_code=503) from None
        return attachment
    except RequestAttachmentError:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise RequestAttachmentError("Attachment could not be saved.", status_code=503) from None
    except Exception:
        db.rollback()
        raise RequestAttachmentError("Attachment could not be saved.", status_code=503) from None
    finally:
        try:
            storage.discard(staged)
        except Exception:
            pass
        # Finalized blobs are never deleted on a failed status update: the
        # committed reservation references them and leaves them quarantined.


def open_request_attachment(
    db: Session,
    *,
    organization_id: UUID,
    membership_id: UUID,
    request_id: UUID,
    attachment_id: UUID,
    storage: AttachmentStorage,
) -> AttachmentDownload:
    try:
        request = get_visible_request(
            db,
            organization_id=organization_id,
            membership_id=membership_id,
            request_id=request_id,
            action="attachment_read",
        )
    except RequestVisibilityError:
        request = None
    if request is None:
        raise RequestAttachmentError("Attachment not found.", status_code=404)

    attachment = db.scalar(
        select(RequestAttachment).where(
            RequestAttachment.organization_id == organization_id,
            RequestAttachment.request_id == request.id,
            RequestAttachment.id == attachment_id,
            RequestAttachment.deleted_at.is_(None),
        )
    )
    if attachment is None:
        raise RequestAttachmentError("Attachment not found.", status_code=404)
    if attachment.scan_status != "CLEAN":
        raise RequestAttachmentError("Attachment is not available for download.", status_code=409)
    if not _SAFE_STORAGE_KEY.fullmatch(attachment.storage_key):
        raise RequestAttachmentError("Attachment is unavailable.", status_code=404)
    try:
        file_object = storage.open(attachment.storage_key)
    except AttachmentStorageError:
        raise RequestAttachmentError("Attachment is unavailable.", status_code=404) from None
    return AttachmentDownload(attachment=attachment, file_object=file_object)
