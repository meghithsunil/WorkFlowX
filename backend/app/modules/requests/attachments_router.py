"""Private request attachment upload and authorized download endpoints."""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.identity.dependencies import CurrentUser
from app.modules.organizations.context import require_active_context
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.attachment_storage import AttachmentStorage
from app.modules.requests.attachments import (
    RequestAttachmentError,
    get_attachment_scanner,
    get_attachment_storage,
    open_request_attachment,
    upload_request_attachment,
)
from app.modules.requests.attachment_scanner import AttachmentScanner
from app.modules.requests.schemas import RequestAttachmentRead

router = APIRouter(
    prefix="/organization/requests/{request_id}/attachments",
    tags=["request attachments"],
)
DatabaseSession = Annotated[Session, Depends(get_db)]
ActiveContext = Annotated[
    tuple[Organization, OrganizationMembership], Depends(require_active_context)
]
AttachmentStore = Annotated[AttachmentStorage, Depends(get_attachment_storage)]
MalwareScanner = Annotated[AttachmentScanner, Depends(get_attachment_scanner)]


def _raise_attachment_error(exc: RequestAttachmentError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@router.post("", response_model=RequestAttachmentRead, status_code=status.HTTP_201_CREATED)
def upload_attachment(
    request_id: UUID,
    user: CurrentUser,
    db: DatabaseSession,
    context: ActiveContext,
    storage: AttachmentStore,
    scanner: MalwareScanner,
    file: UploadFile = File(...),
) -> RequestAttachmentRead:
    organization, membership = context
    try:
        attachment = upload_request_attachment(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            request_id=request_id,
            source=file.file,
            original_filename=file.filename,
            storage=storage,
            scanner=scanner,
        )
    except RequestAttachmentError as exc:
        _raise_attachment_error(exc)
    finally:
        file.file.close()
    return RequestAttachmentRead.model_validate(attachment)


@router.get("/{attachment_id}")
def download_attachment(
    request_id: UUID,
    attachment_id: UUID,
    db: DatabaseSession,
    context: ActiveContext,
    storage: AttachmentStore,
) -> StreamingResponse:
    organization, membership = context
    try:
        result = open_request_attachment(
            db,
            organization_id=organization.id,
            membership_id=membership.id,
            request_id=request_id,
            attachment_id=attachment_id,
            storage=storage,
        )
    except RequestAttachmentError as exc:
        _raise_attachment_error(exc)

    file_object = result.file_object

    def content() -> Iterator[bytes]:
        try:
            while chunk := file_object.read(64 * 1024):
                yield chunk
        finally:
            file_object.close()

    generated_filename = f"attachment-{result.attachment.id}.{result.attachment.storage_key.rsplit('.', 1)[-1]}"
    return StreamingResponse(
        content(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{generated_filename}"',
            "Content-Length": str(result.attachment.size_bytes),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
        background=BackgroundTask(file_object.close),
    )
