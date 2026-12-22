"""Self-service organization registration and tenant membership reads."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.access.models import MembershipRole, Role
from app.modules.identity.dependencies import CurrentUser
from app.modules.organizations.admin_service import actor_codes
from app.modules.organizations.schemas import (
    MembershipResponse,
    OrganizationCreateRequest,
    OrganizationResponse,
)
from app.modules.organizations.service import (
    OrganizationConflictError,
    create_self_service_organization,
    get_member_membership,
    get_member_organization,
)

router = APIRouter(prefix="/organizations", tags=["organizations"])
DatabaseSession = Annotated[Session, Depends(get_db)]


@router.post(
    "",
    response_model=OrganizationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an organization for the authenticated owner",
)
def register_organization(
    payload: OrganizationCreateRequest,
    user: CurrentUser,
    db: DatabaseSession,
) -> OrganizationResponse:
    try:
        organization, _membership = create_self_service_organization(
            db,
            owner=user,
            name=payload.name,
            company_email=str(payload.company_email),
            company_phone=payload.company_phone,
            website=str(payload.website) if payload.website else None,
        )
    except OrganizationConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An organization with this company email already exists.",
        ) from None
    return OrganizationResponse.model_validate(organization, from_attributes=True)


@router.get(
    "/{organization_id}",
    response_model=OrganizationResponse,
    summary="Get organization onboarding information",
)
def organization_detail(
    organization_id: UUID,
    user: CurrentUser,
    db: DatabaseSession,
) -> OrganizationResponse:
    organization = get_member_organization(
        db, user_id=user.id, organization_id=organization_id
    )
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found.")
    return OrganizationResponse.model_validate(organization, from_attributes=True)


@router.get(
    "/{organization_id}/memberships/me",
    response_model=MembershipResponse,
    summary="Get the caller's organization membership",
)
def current_membership(
    organization_id: UUID,
    user: CurrentUser,
    db: DatabaseSession,
) -> MembershipResponse:
    membership = get_member_membership(
        db, user_id=user.id, organization_id=organization_id
    )
    if membership is None:
        raise HTTPException(status_code=404, detail="Organization not found.")
    role_names = list(
        db.scalars(
            select(Role.name)
            .join(
                MembershipRole,
                (MembershipRole.role_id == Role.id)
                & (MembershipRole.organization_id == Role.organization_id),
            )
            .where(
                MembershipRole.organization_id == organization_id,
                MembershipRole.membership_id == membership.id,
            )
        )
    )
    return MembershipResponse(
        id=membership.id,
        organization_id=organization_id,
        status=membership.status,
        roles=role_names,
        permissions=sorted(actor_codes(db, organization_id, membership.id)),
    )
