"""Employee-facing browse endpoints for active, published request forms."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.organizations.context import require_active_context
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.catalog import (
    list_available_request_types,
    list_available_templates,
    list_published_versions,
)
from app.modules.requests.schemas import (
    AvailableRequestTemplateRead,
    AvailableRequestTypeRead,
    PublishedTemplateVersionRead,
)

router = APIRouter(prefix="/organization/request-catalog", tags=["request catalog"])
DatabaseSession = Annotated[Session, Depends(get_db)]
ActiveContext = Annotated[
    tuple[Organization, OrganizationMembership], Depends(require_active_context)
]


@router.get("/types", response_model=list[AvailableRequestTypeRead])
def get_available_types(db: DatabaseSession, context: ActiveContext):
    organization, _membership = context
    return [
        AvailableRequestTypeRead.model_validate(item)
        for item in list_available_request_types(db, organization_id=organization.id)
    ]


@router.get("/templates", response_model=list[AvailableRequestTemplateRead])
def get_available_templates(
    db: DatabaseSession,
    context: ActiveContext,
    request_type_id: UUID | None = None,
):
    organization, _membership = context
    return [
        AvailableRequestTemplateRead.model_validate(item)
        for item in list_available_templates(
            db,
            organization_id=organization.id,
            request_type_id=request_type_id,
        )
    ]


@router.get(
    "/templates/{template_id}/versions",
    response_model=list[PublishedTemplateVersionRead],
)
def get_published_versions(
    template_id: UUID,
    db: DatabaseSession,
    context: ActiveContext,
):
    organization, _membership = context
    versions = list_published_versions(
        db, organization_id=organization.id, template_id=template_id
    )
    if not versions:
        raise HTTPException(status_code=404, detail="Published request template not found.")
    return [PublishedTemplateVersionRead.model_validate(item) for item in versions]
