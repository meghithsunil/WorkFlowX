"""Organization context and organization-scoped administration APIs."""
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Header, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.connection import get_db
from app.modules.audit.service import write_audit_event as audit
from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.identity.dependencies import CurrentUser
from app.modules.organizations.context import require_permission
from app.modules.organizations.models import (AuditEvent, Department, DepartmentMembership,
    Organization, OrganizationInvitation, OrganizationMembership)
from app.modules.organizations.admin_service import (AdministrationError, PLATFORM_PERMISSION_PREFIXES, accept_invitation,
    actor_codes, can_grant, change_department_parent, create_invitation,
    deactivate_department, set_membership_status, transfer_owner)

router = APIRouter(tags=["organization administration"])
DB = Annotated[Session, Depends(get_db)]


class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    role_ids: list[UUID] = Field(default_factory=list, max_length=30)
    department_ids: list[UUID] = Field(default_factory=list, max_length=30)


class AcceptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=40, max_length=128)


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str


class DepartmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=150)
    parent_department_id: UUID | None = None


class ParentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parent_department_id: UUID | None


class RoleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    permission_ids: list[UUID] = Field(default_factory=list, max_length=100)


class PermissionIdsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    permission_ids: list[UUID] = Field(max_length=100)


def err(exc: AdministrationError):
    raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get("/me/organizations")
def list_user_organizations(user: CurrentUser, db: DB):
    rows = db.execute(select(Organization, OrganizationMembership).join(OrganizationMembership)
                      .where(OrganizationMembership.user_id == user.id,
                             OrganizationMembership.status == "active")).all()
    return [{"id": org.id, "name": org.name, "slug": org.slug,
             "status": org.status, "is_active": org.is_active,
             "membership_id": member.id} for org, member in rows]


@router.post("/me/organization-context")
def select_organization_context(user: CurrentUser, db: DB,
                                organization_id: Annotated[UUID, Header(alias="X-Organization-ID")]):
    member = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.user_id == user.id,
        OrganizationMembership.status == "active"))
    org = db.get(Organization, organization_id)
    if member is None or org is None:
        raise HTTPException(404, "Organization membership not found.")
    return {"organization_id": org.id, "status": org.status,
            "is_active": org.is_active, "business_operations_enabled": org.is_active and org.status == "active"}


@router.post("/organization-invitations/accept")
def accept_invite(payload: AcceptIn, user: CurrentUser, db: DB):
    try:
        member = accept_invitation(db, actor=user, raw_token=payload.token)
    except AdministrationError as exc:
        err(exc)
    return {"membership_id": member.id, "organization_id": member.organization_id,
            "status": member.status}


@router.post("/organization/invitations", status_code=201)
def invite_employee(payload: InviteIn, user: CurrentUser, db: DB,
                    ctx=Depends(require_permission("organization.members.manage"))):
    org, actor_membership = ctx
    if settings.environment.casefold() not in {"development", "dev", "local", "test", "testing"}:
        raise HTTPException(503, "Invitations are disabled until verified email delivery is configured.")
    try:
        invitation, raw_token = create_invitation(
            db, actor=user, org=org, actor_membership=actor_membership,
            email=str(payload.email), role_ids=payload.role_ids,
            department_ids=payload.department_ids)
    except AdministrationError as exc:
        err(exc)
    db.commit()
    response: dict[str, object] = {
        "id": invitation.id,
        "email": invitation.email,
        "status": invitation.status,
        "expires_at": invitation.expires_at,
    }
    if settings.can_expose_dev_invitation_token:
        response["dev_invitation_token"] = raw_token
    return response


@router.get("/organization/invitations")
def list_invitations(db: DB, ctx=Depends(require_permission("organization.members.manage"))):
    org, _ = ctx
    invitations = db.scalars(select(OrganizationInvitation).where(
        OrganizationInvitation.organization_id == org.id).order_by(
        OrganizationInvitation.created_at.desc())).all()
    return [{"id": i.id, "email": i.email, "status": i.status,
             "expires_at": i.expires_at, "accepted_at": i.accepted_at}
            for i in invitations]


@router.delete("/organization/invitations/{invitation_id}", status_code=204)
def revoke_invitation(invitation_id: UUID, user: CurrentUser, db: DB,
                      ctx=Depends(require_permission("organization.members.manage"))):
    org, _ = ctx
    invitation = db.get(OrganizationInvitation, invitation_id)
    if invitation is None or invitation.organization_id != org.id:
        raise HTTPException(404, "Invitation not found.")
    if invitation.status != "pending":
        raise HTTPException(409, "Only pending invitations can be revoked.")
    invitation.status = "revoked"
    audit(db, user, org.id, "invitation.revoked", "invitation", invitation.id)
    db.commit()


@router.get("/organization/memberships")
def list_memberships(db: DB, ctx=Depends(require_permission("organization.members.manage"))):
    org, _ = ctx
    rows = db.execute(select(OrganizationMembership, ).where(
        OrganizationMembership.organization_id == org.id)).scalars().all()
    return [{"id": m.id, "user_id": m.user_id, "status": m.status, "title": m.title}
            for m in rows]


@router.patch("/organization/memberships/{membership_id}")
def update_membership(membership_id: UUID, payload: StatusIn, user: CurrentUser, db: DB,
                      ctx=Depends(require_permission("organization.members.manage"))):
    org, actor_member = ctx
    member = db.get(OrganizationMembership, membership_id)
    if member is None or member.organization_id != org.id:
        raise HTTPException(404, "Membership not found.")
    try:
        set_membership_status(db, actor=user, org=org, membership=member, status=payload.status)
    except AdministrationError as exc:
        err(exc)
    return {"id": member.id, "status": member.status}


@router.post("/organization/memberships/{membership_id}/transfer-owner")
def owner_transfer(membership_id: UUID, user: CurrentUser, db: DB,
                   ctx=Depends(require_permission("organization.members.manage"))):
    org, actor_member = ctx
    target = db.get(OrganizationMembership, membership_id)
    if target is None or target.organization_id != org.id:
        raise HTTPException(404, "Membership not found.")
    # Only a current Owner can transfer ownership.
    owner_id = db.scalar(select(Role.id).join(MembershipRole).where(
        MembershipRole.organization_id == org.id, MembershipRole.membership_id == actor_member.id,
        Role.name == "Owner", Role.organization_id == org.id))
    if owner_id is None:
        raise HTTPException(403, "Only the current Owner can transfer ownership.")
    try:
        transfer_owner(db, actor=user, org=org, source=actor_member, target=target)
    except AdministrationError as exc:
        err(exc)
    return {"owner_membership_id": target.id}


@router.get("/organization/departments")
def list_departments(db: DB, ctx=Depends(require_permission("organization.read"))):
    org, _ = ctx
    depts = db.scalars(select(Department).where(Department.organization_id == org.id)).all()
    return [{"id": d.id, "name": d.name, "parent_department_id": d.parent_department_id,
             "is_active": d.is_active} for d in depts]


@router.post("/organization/departments", status_code=201)
def create_department(payload: DepartmentIn, user: CurrentUser, db: DB,
                      ctx=Depends(require_permission("organization.departments.manage"))):
    org, _ = ctx
    dept = Department(organization_id=org.id, name=payload.name.strip(),
                      parent_department_id=None, is_active=True)
    db.add(dept); db.flush()
    try:
        change_department_parent(db, org=org, department=dept, parent_id=payload.parent_department_id)
    except AdministrationError as exc:
        db.rollback(); err(exc)
    audit(db, user, org.id, "department.created", "department", dept.id)
    db.commit()
    return {"id": dept.id, "name": dept.name, "parent_department_id": dept.parent_department_id}


@router.patch("/organization/departments/{department_id}")
def update_department(department_id: UUID, payload: DepartmentIn, user: CurrentUser, db: DB,
                      ctx=Depends(require_permission("organization.departments.manage"))):
    org, _ = ctx
    dept = db.get(Department, department_id)
    if dept is None or dept.organization_id != org.id: raise HTTPException(404, "Department not found.")
    dept.name = payload.name.strip()
    try: change_department_parent(db, org=org, department=dept, parent_id=payload.parent_department_id)
    except AdministrationError as exc: db.rollback(); err(exc)
    audit(db, user, org.id, "department.updated", "department", dept.id); db.commit()
    return {"id": dept.id, "name": dept.name, "parent_department_id": dept.parent_department_id}


@router.post("/organization/departments/{department_id}/deactivate")
def deactivate_dept(department_id: UUID, user: CurrentUser, db: DB,
                    ctx=Depends(require_permission("organization.departments.manage"))):
    org, _ = ctx; dept = db.get(Department, department_id)
    if dept is None or dept.organization_id != org.id: raise HTTPException(404, "Department not found.")
    try: deactivate_department(db, actor=user, org=org, department=dept)
    except AdministrationError as exc: err(exc)
    return {"id": dept.id, "is_active": dept.is_active}


@router.post("/organization/departments/{department_id}/members/{membership_id}")
def assign_department(department_id: UUID, membership_id: UUID, user: CurrentUser, db: DB,
                      ctx=Depends(require_permission("organization.departments.manage"))):
    org, _ = ctx
    dept, member = db.get(Department, department_id), db.get(OrganizationMembership, membership_id)
    if dept is None or member is None or dept.organization_id != org.id or member.organization_id != org.id:
        raise HTTPException(404, "Department or membership not found.")
    if not dept.is_active or member.status != "active": raise HTTPException(409, "Active department and membership required.")
    db.scalar(select(Organization).where(Organization.id == org.id).with_for_update())
    db.merge(DepartmentMembership(organization_id=org.id, membership_id=member.id, department_id=dept.id))
    audit(db, user, org.id, "department.employee_assigned", "membership", member.id,
          {"department_id": str(dept.id)}); db.commit(); return {"assigned": True}


@router.delete("/organization/departments/{department_id}/members/{membership_id}", status_code=204)
def unassign_department(department_id: UUID, membership_id: UUID, user: CurrentUser, db: DB,
                        ctx=Depends(require_permission("organization.departments.manage"))):
    org, _ = ctx
    dept, member = db.get(Department, department_id), db.get(OrganizationMembership, membership_id)
    if dept is None or member is None or dept.organization_id != org.id or member.organization_id != org.id:
        raise HTTPException(404, "Department or membership not found.")
    db.execute(delete(DepartmentMembership).where(DepartmentMembership.organization_id == org.id,
        DepartmentMembership.department_id == dept.id, DepartmentMembership.membership_id == member.id))
    audit(db, user, org.id, "department.employee_unassigned", "membership", member.id,
          {"department_id": str(dept.id)}); db.commit()


@router.get("/organization/permissions")
def list_permissions(db: DB, ctx=Depends(require_permission("organization.roles.manage"))):
    org, member = ctx; allowed = actor_codes(db, org.id, member.id)
    permissions = [p for p in db.scalars(select(Permission)).all()
                   if not p.code.startswith(PLATFORM_PERMISSION_PREFIXES)]
    return [{"id": p.id, "code": p.code, "description": p.description,
             "grantable_by_actor": p.code in allowed} for p in permissions]


@router.get("/organization/roles")
def list_roles(db: DB, ctx=Depends(require_permission("organization.roles.manage"))):
    org, _ = ctx; roles = db.scalars(select(Role).where(Role.organization_id == org.id)).all()
    return [{"id": r.id, "name": r.name, "description": r.description,
             "is_system": r.is_system, "is_active": r.is_active,
             "permissions": [p.code for p in r.permissions]} for r in roles]


@router.post("/organization/roles", status_code=201)
def create_role(payload: RoleIn, user: CurrentUser, db: DB,
                ctx=Depends(require_permission("organization.roles.manage"))):
    org, actor_member = ctx
    if payload.name.strip().casefold() == "owner": raise HTTPException(422, "Reserved role name.")
    try: can_grant(db, org.id, actor_member.id, payload.permission_ids)
    except AdministrationError as exc: err(exc)
    role = Role(organization_id=org.id, name=payload.name.strip(), description=payload.description, is_system=False)
    role.permissions = db.scalars(select(Permission).where(Permission.id.in_(payload.permission_ids))).all()
    db.add(role); db.flush(); audit(db, user, org.id, "role.created", "role", role.id); db.commit()
    return {"id": role.id, "name": role.name, "is_system": False}


@router.put("/organization/roles/{role_id}/permissions")
def update_role_permissions(role_id: UUID, payload: PermissionIdsIn, user: CurrentUser, db: DB,
                            ctx=Depends(require_permission("organization.roles.manage"))):
    org, actor_member = ctx; role = db.get(Role, role_id)
    if role is None or role.organization_id != org.id: raise HTTPException(404, "Role not found.")
    if role.is_system: raise HTTPException(409, "System roles cannot be modified.")
    try: can_grant(db, org.id, actor_member.id, payload.permission_ids)
    except AdministrationError as exc: err(exc)
    role.permissions = db.scalars(select(Permission).where(Permission.id.in_(payload.permission_ids))).all()
    audit(db, user, org.id, "role.permissions_updated", "role", role.id); db.commit(); return {"id": role.id}


@router.post("/organization/roles/{role_id}/deactivate")
def deactivate_role(role_id: UUID, user: CurrentUser, db: DB,
                    ctx=Depends(require_permission("organization.roles.manage"))):
    org, _ = ctx; role = db.get(Role, role_id)
    if role is None or role.organization_id != org.id: raise HTTPException(404, "Role not found.")
    if role.is_system: raise HTTPException(409, "System roles cannot be deactivated.")
    role.is_active = False; audit(db, user, org.id, "role.deactivated", "role", role.id); db.commit()
    return {"id": role.id, "is_active": role.is_active}


@router.post("/organization/memberships/{membership_id}/roles/{role_id}")
def assign_role(membership_id: UUID, role_id: UUID, user: CurrentUser, db: DB,
                ctx=Depends(require_permission("organization.members.manage"))):
    org, actor_member = ctx; member, role = db.get(OrganizationMembership, membership_id), db.get(Role, role_id)
    if member is None or role is None or member.organization_id != org.id or role.organization_id != org.id:
        raise HTTPException(404, "Membership or role not found.")
    if member.status != "active": raise HTTPException(409, "Only active memberships can receive roles.")
    if role.is_system or not role.is_active: raise HTTPException(409, "Role cannot be assigned directly.")
    if not set(p.code for p in role.permissions).issubset(actor_codes(db, org.id, actor_member.id)):
        raise HTTPException(403, "Cannot assign permissions the acting administrator does not hold.")
    if any(p.code.startswith(PLATFORM_PERMISSION_PREFIXES) for p in role.permissions):
        raise HTTPException(403, "Platform privileges cannot be assigned through organization roles.")
    db.merge(MembershipRole(organization_id=org.id, membership_id=member.id, role_id=role.id))
    audit(db, user, org.id, "role.assigned", "membership", member.id, {"role_id": str(role.id)})
    db.commit(); return {"assigned": True}


@router.delete("/organization/memberships/{membership_id}/roles/{role_id}", status_code=204)
def revoke_role(membership_id: UUID, role_id: UUID, user: CurrentUser, db: DB,
                ctx=Depends(require_permission("organization.members.manage"))):
    org, _ = ctx; member, role = db.get(OrganizationMembership, membership_id), db.get(Role, role_id)
    if member is None or role is None or member.organization_id != org.id or role.organization_id != org.id:
        raise HTTPException(404, "Membership or role not found.")
    if role.is_system: raise HTTPException(409, "System roles require an Owner transfer operation.")
    db.execute(delete(MembershipRole).where(MembershipRole.organization_id == org.id,
        MembershipRole.membership_id == member.id, MembershipRole.role_id == role.id))
    audit(db, user, org.id, "role.revoked", "membership", member.id, {"role_id": str(role.id)})
    db.commit()


@router.get("/organization/audit-events")
def list_audit_events(db: DB, ctx=Depends(require_permission("organization.read"))):
    org, _ = ctx; events = db.scalars(select(AuditEvent).where(AuditEvent.organization_id == org.id)
                                     .order_by(AuditEvent.created_at.desc()).limit(200)).all()
    return [{"id": e.id, "action": e.action, "entity_type": e.entity_type,
             "entity_id": e.entity_id, "metadata": json.loads(e.metadata_json),
             "created_at": e.created_at} for e in events]
