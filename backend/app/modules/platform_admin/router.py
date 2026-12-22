"""Platform-admin-only enterprise application review routes."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.identity.dependencies import CurrentUser
from app.modules.organizations.schemas import (
    ApplicationRejectRequest,
    OrganizationApplicationResponse,
    OrganizationResponse,
)
from app.modules.organizations.service import OrganizationConflictError
from app.modules.platform_admin.dependencies import CurrentPlatformAdministrator
from app.modules.platform_admin.service import (
    ApplicationNotPendingError,
    InvalidOrganizationTransitionError,
    activate_organization,
    approve_application,
    list_applications,
    list_organizations,
    reject_application,
    suspend_organization,
)

router = APIRouter(prefix="/platform/organization-applications", tags=["platform administration"])
DatabaseSession = Annotated[Session, Depends(get_db)]


@router.get(
    "",
    response_model=list[OrganizationApplicationResponse],
    summary="List pending enterprise applications",
)
def pending_applications(
    _admin: CurrentPlatformAdministrator,
    db: DatabaseSession,
) -> list[OrganizationApplicationResponse]:
    return [
        OrganizationApplicationResponse.model_validate(item, from_attributes=True)
        for item in list_applications(db)
    ]


@router.post(
    "/{application_id}/approve",
    response_model=OrganizationApplicationResponse,
    summary="Approve an enterprise application",
)
def approve(
    application_id: UUID,
    admin: CurrentPlatformAdministrator,
    db: DatabaseSession,
) -> OrganizationApplicationResponse:
    try:
        application = approve_application(
            db, application_id=application_id, reviewer=admin
        )
    except ApplicationNotPendingError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Application has already been reviewed.",
        ) from None
    except OrganizationConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An organization with this company email already exists.",
        ) from None
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Application cannot be approved.",
        ) from None
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    return OrganizationApplicationResponse.model_validate(
        application, from_attributes=True
    )


class PlatformOrganizationPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[OrganizationResponse]
    total: int
    page: int
    page_size: int


organizations_router = APIRouter(
    prefix="/platform/organizations", tags=["platform administration"]
)


@organizations_router.get(
    "",
    response_model=PlatformOrganizationPage,
    summary="List organizations for platform administration",
)
def list_platform_organizations(
    _admin: CurrentPlatformAdministrator,
    db: DatabaseSession,
    status_filter: Literal["pending_verification", "active", "suspended"] | None = Query(
        default=None, alias="status"
    ),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PlatformOrganizationPage:
    items, total = list_organizations(
        db,
        status_filter=status_filter,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return PlatformOrganizationPage(
        items=[OrganizationResponse.model_validate(item, from_attributes=True) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@organizations_router.post(
    "/{organization_id}/activate",
    response_model=OrganizationResponse,
    summary="Activate a pending or suspended organization",
)
def activate_platform_organization(
    organization_id: UUID,
    _admin: CurrentPlatformAdministrator,
    actor: CurrentUser,
    db: DatabaseSession,
) -> OrganizationResponse:
    try:
        organization = activate_organization(
            db, organization_id=organization_id, actor=actor
        )
    except InvalidOrganizationTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found.")
    return OrganizationResponse.model_validate(organization, from_attributes=True)


@organizations_router.post(
    "/{organization_id}/suspend",
    response_model=OrganizationResponse,
    summary="Suspend an active organization",
)
def suspend_platform_organization(
    organization_id: UUID,
    _admin: CurrentPlatformAdministrator,
    actor: CurrentUser,
    db: DatabaseSession,
) -> OrganizationResponse:
    try:
        organization = suspend_organization(
            db, organization_id=organization_id, actor=actor
        )
    except InvalidOrganizationTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found.")
    return OrganizationResponse.model_validate(organization, from_attributes=True)


@router.post(
    "/{application_id}/reject",
    response_model=OrganizationApplicationResponse,
    summary="Reject an enterprise application",
)
def reject(
    application_id: UUID,
    payload: ApplicationRejectRequest,
    admin: CurrentPlatformAdministrator,
    db: DatabaseSession,
) -> OrganizationApplicationResponse:
    try:
        reason = payload.normalized_reason()
        application = reject_application(
            db,
            application_id=application_id,
            reviewer=admin,
            reason=reason,
        )
    except ApplicationNotPendingError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Application has already been reviewed.",
        ) from None
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A rejection reason is required.",
        ) from None
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    return OrganizationApplicationResponse.model_validate(
        application, from_attributes=True
    )


class PlatformOrganizationPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[OrganizationResponse]
    total: int
    page: int
    page_size: int


organizations_router = APIRouter(
    prefix="/platform/organizations", tags=["platform administration"]
)


@organizations_router.get(
    "",
    response_model=PlatformOrganizationPage,
    summary="List organizations for platform administration",
)
def list_platform_organizations(
    _admin: CurrentPlatformAdministrator,
    db: DatabaseSession,
    status_filter: Literal["pending_verification", "active", "suspended"] | None = Query(
        default=None, alias="status"
    ),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PlatformOrganizationPage:
    items, total = list_organizations(
        db,
        status_filter=status_filter,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return PlatformOrganizationPage(
        items=[OrganizationResponse.model_validate(item, from_attributes=True) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@organizations_router.post(
    "/{organization_id}/activate",
    response_model=OrganizationResponse,
    summary="Activate a pending or suspended organization",
)
def activate_platform_organization(
    organization_id: UUID,
    _admin: CurrentPlatformAdministrator,
    actor: CurrentUser,
    db: DatabaseSession,
) -> OrganizationResponse:
    try:
        organization = activate_organization(
            db, organization_id=organization_id, actor=actor
        )
    except InvalidOrganizationTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found.")
    return OrganizationResponse.model_validate(organization, from_attributes=True)


@organizations_router.post(
    "/{organization_id}/suspend",
    response_model=OrganizationResponse,
    summary="Suspend an active organization",
)
def suspend_platform_organization(
    organization_id: UUID,
    _admin: CurrentPlatformAdministrator,
    actor: CurrentUser,
    db: DatabaseSession,
) -> OrganizationResponse:
    try:
        organization = suspend_organization(
            db, organization_id=organization_id, actor=actor
        )
    except InvalidOrganizationTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found.")
    return OrganizationResponse.model_validate(organization, from_attributes=True)
