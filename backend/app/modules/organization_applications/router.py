"""Authenticated company representative application routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.identity.dependencies import CurrentUser
from app.modules.organization_applications.schemas import (
    OrganizationApplicationCreateRequest,
    OrganizationApplicationResponse,
)
from app.modules.organization_applications.service import (
    DuplicateApplicationError,
    get_applicant_application,
    submit_application,
)

router = APIRouter(prefix="/organization-applications", tags=["organization applications"])
DatabaseSession = Annotated[Session, Depends(get_db)]


@router.post(
    "",
    response_model=OrganizationApplicationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit an enterprise organization application",
)
def create_application(
    payload: OrganizationApplicationCreateRequest,
    user: CurrentUser,
    db: DatabaseSession,
) -> OrganizationApplicationResponse:
    try:
        application = submit_application(
            db,
            applicant=user,
            company_name=payload.name,
            company_email=str(payload.company_email),
            company_phone=payload.company_phone,
            website=str(payload.website) if payload.website else None,
        )
    except DuplicateApplicationError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An application or organization already exists for this company email.",
        ) from None
    return OrganizationApplicationResponse.model_validate(
        application, from_attributes=True
    )


@router.get(
    "/{application_id}",
    response_model=OrganizationApplicationResponse,
    summary="Get an application submitted by the caller",
)
def application_detail(
    application_id: UUID,
    user: CurrentUser,
    db: DatabaseSession,
) -> OrganizationApplicationResponse:
    application = get_applicant_application(
        db, application_id=application_id, applicant_user_id=user.id
    )
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    return OrganizationApplicationResponse.model_validate(
        application, from_attributes=True
    )
