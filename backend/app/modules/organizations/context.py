"""Organization context and permission dependencies for tenant APIs."""
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.identity.dependencies import CurrentUser
from app.modules.organizations.models import Organization, OrganizationMembership


def get_organization_context(
    user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
) -> tuple[Organization, OrganizationMembership]:
    row = db.execute(
        select(Organization, OrganizationMembership)
        .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
        .where(Organization.id == organization_id, OrganizationMembership.user_id == user.id,
               OrganizationMembership.status == "active")
    ).first()
    if row is None:
        raise HTTPException(404, "Organization membership not found.")
    organization, membership = row
    return organization, membership


def require_active_context(context=Depends(get_organization_context)):
    organization, membership = context
    if organization.status != "active" or not organization.is_active:
        raise HTTPException(403, "Organization is not active.")
    return organization, membership


def require_permission(code: str):
    def dependency(context=Depends(require_active_context), db: Session = Depends(get_db)):
        organization, membership = context
        granted = db.scalar(
            select(Permission.id).join(Role.permissions)
            .join(MembershipRole, MembershipRole.role_id == Role.id)
            .where(MembershipRole.organization_id == organization.id,
                   MembershipRole.membership_id == membership.id,
                   Role.organization_id == organization.id, Role.is_active.is_(True),
                   Permission.code == code)
        )
        if granted is None:
            raise HTTPException(403, "Organization permission is required.")
        return organization, membership
    return dependency


OrganizationContext = Annotated[tuple[Organization, OrganizationMembership], Depends(get_organization_context)]
