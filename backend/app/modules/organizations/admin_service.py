"""Transactional organization administration use cases."""
import hashlib
import json
import secrets
import threading
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.audit.service import write_audit_event as audit
from app.modules.identity.models import User
from app.modules.organizations.models import (
    Department, DepartmentMembership, Organization,
    OrganizationInvitation, OrganizationMembership,
)

OWNER_ROLE = "Owner"
PLATFORM_PERMISSION_PREFIXES = ("platform.", "platform_", "platform:")
_hierarchy_locks = tuple(threading.RLock() for _ in range(64))
_held_lock_info_key = "workflowx_hierarchy_locks"


@event.listens_for(Session, "after_transaction_end")
def _release_hierarchy_locks_after_transaction(session: Session, transaction) -> None:
    if transaction.parent is None:
        for lock in session.info.pop(_held_lock_info_key, set()):
            lock.release()


class AdministrationError(ValueError):
    pass


def actor_codes(db: Session, org_id: UUID, membership_id: UUID) -> set[str]:
    return set(db.scalars(select(Permission.code).join(Role.permissions)
                          .join(MembershipRole, MembershipRole.role_id == Role.id)
                          .where(MembershipRole.organization_id == org_id,
                                 MembershipRole.membership_id == membership_id,
                                 Role.organization_id == org_id, Role.is_active.is_(True))))


def can_grant(db: Session, org_id: UUID, membership_id: UUID, permission_ids: list[UUID]) -> None:
    permitted = actor_codes(db, org_id, membership_id)
    rows = db.scalars(select(Permission).where(Permission.id.in_(permission_ids))).all() if permission_ids else []
    if len(rows) != len(set(permission_ids)) or any(p.code.startswith(PLATFORM_PERMISSION_PREFIXES) for p in rows):
        raise AdministrationError("Requested permissions are unavailable.")
    if not set(p.code for p in rows).issubset(permitted):
        raise AdministrationError("Cannot grant permissions the acting administrator does not hold.")


def create_invitation(db: Session, *, actor: User, org: Organization,
                      actor_membership: OrganizationMembership, email: str,
                      role_ids: list[UUID], department_ids: list[UUID],
                      expiry_hours: int = 72) -> tuple[OrganizationInvitation, str]:
    # Serialize invitation/membership administration per tenant in MySQL.
    db.scalar(select(Organization).where(Organization.id == org.id).with_for_update())
    normalized = email.strip().casefold()
    if not normalized or len(normalized) > 320:
        raise AdministrationError("A valid invitation email is required.")
    if role_ids:
        roles = db.scalars(select(Role).where(Role.organization_id == org.id,
                                              Role.id.in_(role_ids), Role.is_active.is_(True))).all()
        if len(roles) != len(set(role_ids)) or any(r.is_system for r in roles):
            raise AdministrationError("Requested roles are unavailable.")
        held = actor_codes(db, org.id, actor_membership.id)
        if any(any(p.code.startswith(PLATFORM_PERMISSION_PREFIXES) for p in role.permissions)
               or not {p.code for p in role.permissions}.issubset(held) for role in roles):
            raise AdministrationError("Cannot invite an employee with permissions you do not hold.")
    if department_ids:
        depts = db.scalars(select(Department).where(Department.organization_id == org.id,
                                                   Department.id.in_(department_ids), Department.is_active.is_(True))).all()
        if len(depts) != len(set(department_ids)):
            raise AdministrationError("Requested departments are unavailable.")
    token = secrets.token_urlsafe(32)
    invitation = OrganizationInvitation(
        organization_id=org.id, email=normalized,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        invited_by_membership_id=actor_membership.id,
        expires_at=datetime.now(UTC) + timedelta(hours=expiry_hours),
        role_ids_json=json.dumps([str(x) for x in role_ids]),
        department_ids_json=json.dumps([str(x) for x in department_ids]),
    )
    db.add(invitation)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        exists = db.scalar(select(OrganizationInvitation.id).where(
            OrganizationInvitation.organization_id == org.id,
            OrganizationInvitation.email == normalized,
            OrganizationInvitation.status == "pending"))
        if exists is not None:
            raise AdministrationError("A pending invitation already exists for this email.") from None
        raise
    audit(db, actor, org.id, "invitation.created", "invitation", invitation.id)
    return invitation, token


def accept_invitation(db: Session, *, actor: User, raw_token: str) -> OrganizationMembership:
    if not actor.email_verified:
        raise AdministrationError("Verified account email is required.")
    digest = hashlib.sha256(raw_token.encode()).hexdigest()
    invitation = db.scalar(select(OrganizationInvitation).where(
        OrganizationInvitation.token_hash == digest).with_for_update())
    now = datetime.now(UTC)
    if invitation is None or invitation.status != "pending":
        raise AdministrationError("Invitation is invalid or has already been used.")
    expires = invitation.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    if expires <= now:
        invitation.status = "expired"
        db.commit()
        raise AdministrationError("Invitation has expired.")
    if actor.email.strip().casefold() != invitation.email:
        raise AdministrationError("Authenticated account does not match invitation.")
    org = db.scalar(select(Organization).where(Organization.id == invitation.organization_id).with_for_update())
    if org is None or not org.is_active or org.status != "active":
        raise AdministrationError("Organization is not active.")
    membership = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == org.id,
        OrganizationMembership.user_id == actor.id).with_for_update())
    if membership is None:
        membership = OrganizationMembership(organization_id=org.id, user_id=actor.id, status="active")
        db.add(membership)
        db.flush()
    elif membership.status != "active":
        # Do not silently restore grants from an old membership; only the
        # grants explicitly attached to this invitation are restored.
        db.execute(delete(MembershipRole).where(
            MembershipRole.organization_id == org.id,
            MembershipRole.membership_id == membership.id))
        db.execute(delete(DepartmentMembership).where(
            DepartmentMembership.organization_id == org.id,
            DepartmentMembership.membership_id == membership.id))
        membership.status = "active"
        membership.deactivated_at = None
        membership.removed_at = None
    for rid in json.loads(invitation.role_ids_json):
        role = db.get(Role, UUID(rid))
        if role and role.organization_id == org.id and role.is_active and not role.is_system:
            db.add(MembershipRole(organization_id=org.id, membership_id=membership.id, role_id=role.id))
    for did in json.loads(invitation.department_ids_json):
        department = db.get(Department, UUID(did))
        if department and department.organization_id == org.id and department.is_active:
            db.add(DepartmentMembership(organization_id=org.id, membership_id=membership.id, department_id=department.id))
    invitation.status, invitation.accepted_by_user_id = "accepted", actor.id
    invitation.accepted_at, invitation.membership_id = now, membership.id
    audit(db, actor, org.id, "invitation.accepted", "invitation", invitation.id)
    db.commit()
    return membership


def set_membership_status(db: Session, *, actor: User, org: Organization,
                          membership: OrganizationMembership, status: str) -> None:
    db.scalar(select(Organization).where(Organization.id == org.id).with_for_update())
    current_membership = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.id == membership.id,
        OrganizationMembership.organization_id == org.id).with_for_update().execution_options(populate_existing=True))
    if current_membership is None or current_membership.status == "removed":
        raise AdministrationError("Membership is unavailable.")
    if status not in {"active", "inactive", "removed"}:
        raise AdministrationError("Invalid membership state.")
    is_owner = db.scalar(select(Role.id).join(MembershipRole, MembershipRole.role_id == Role.id)
                         .where(MembershipRole.organization_id == org.id,
                                MembershipRole.membership_id == current_membership.id,
                                Role.name == OWNER_ROLE).with_for_update()) is not None
    if is_owner and status != "active":
        raise AdministrationError("Use Owner transfer before changing an Owner membership.")
    current_membership.status = status
    current_membership.deactivated_at = datetime.now(UTC) if status == "inactive" else None
    current_membership.removed_at = datetime.now(UTC) if status == "removed" else None
    if status == "removed":
        db.execute(delete(MembershipRole).where(
            MembershipRole.organization_id == org.id,
            MembershipRole.membership_id == current_membership.id))
        db.execute(delete(DepartmentMembership).where(
            DepartmentMembership.organization_id == org.id,
            DepartmentMembership.membership_id == current_membership.id))
    audit(db, actor, org.id, f"membership.{status}", "membership", current_membership.id)
    db.commit()


def transfer_owner(db: Session, *, actor: User, org: Organization,
                   source: OrganizationMembership, target: OrganizationMembership) -> None:
    db.scalar(select(Organization).where(Organization.id == org.id).with_for_update())
    source = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.id == source.id, OrganizationMembership.organization_id == org.id
    ).with_for_update().execution_options(populate_existing=True))
    target = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.id == target.id, OrganizationMembership.organization_id == org.id
    ).with_for_update().execution_options(populate_existing=True))
    if source is None or target is None or source.id == target.id or target.status != "active":
        raise AdministrationError("Owner transfer target is unavailable.")
    owner_role = db.scalar(select(Role).where(Role.organization_id == org.id, Role.name == OWNER_ROLE,
        Role.is_system.is_(True)).with_for_update().execution_options(populate_existing=True))
    if owner_role is None:
        raise AdministrationError("Owner role is unavailable.")
    source_assignment = db.scalar(select(MembershipRole).where(
        MembershipRole.organization_id == org.id, MembershipRole.membership_id == source.id,
        MembershipRole.role_id == owner_role.id).with_for_update())
    if source_assignment is None:
        raise AdministrationError("Only the current Owner can transfer ownership.")
    assignment = db.scalar(select(MembershipRole).where(
        MembershipRole.organization_id == org.id, MembershipRole.membership_id == target.id,
        MembershipRole.role_id == owner_role.id).with_for_update())
    if assignment is None:
        db.add(MembershipRole(organization_id=org.id, membership_id=target.id, role_id=owner_role.id))
        db.flush()
    db.execute(delete(MembershipRole).where(MembershipRole.organization_id == org.id,
             MembershipRole.membership_id == source.id, MembershipRole.role_id == owner_role.id))
    audit(db, actor, org.id, "owner.transferred", "membership", target.id,
          {"previous_owner_membership_id": str(source.id)})
    db.commit()


def change_department_parent(db: Session, *, org: Organization, department: Department,
                             parent_id: UUID | None) -> None:
    # MySQL row locking handles multiple workers; this striped lock also makes
    # the invariant hold under SQLite and concurrent calls within one process.
    lock = _hierarchy_locks[org.id.int % len(_hierarchy_locks)]
    held_locks = db.info.setdefault(_held_lock_info_key, set())
    if lock not in held_locks:
        lock.acquire()
        held_locks.add(lock)
    _change_department_parent_locked(db, org=org, department=department, parent_id=parent_id)


def _change_department_parent_locked(db: Session, *, org: Organization, department: Department,
                                     parent_id: UUID | None) -> None:
    db.scalar(select(Organization).where(Organization.id == org.id).with_for_update())
    if department.organization_id != org.id or parent_id == department.id:
        raise AdministrationError("Invalid department hierarchy.")
    departments = db.scalars(select(Department).where(
        Department.organization_id == org.id).with_for_update().execution_options(populate_existing=True)).all()
    department_map = {item.id: item for item in departments}
    current_department = department_map.get(department.id)
    if current_department is None:
        raise AdministrationError("Department is unavailable.")
    parent = department_map.get(parent_id) if parent_id else None
    if parent_id and parent is None:
        raise AdministrationError("Parent department is unavailable.")
    cursor = parent
    seen: set[UUID] = set()
    while cursor is not None:
        if cursor.id == department.id or cursor.id in seen:
            raise AdministrationError("Department hierarchy cannot contain a cycle.")
        seen.add(cursor.id)
        cursor = department_map.get(cursor.parent_department_id) if cursor.parent_department_id else None
    current_department.parent_department_id = parent_id
    db.flush()


def deactivate_department(db: Session, *, actor: User, org: Organization, department: Department) -> None:
    db.scalar(select(Organization).where(Organization.id == org.id).with_for_update())
    if department.organization_id != org.id:
        raise AdministrationError("Department is unavailable.")
    departments = db.scalars(select(Department).where(
        Department.organization_id == org.id).with_for_update().execution_options(populate_existing=True)).all()
    current_department = next((item for item in departments if item.id == department.id), None)
    if current_department is None:
        raise AdministrationError("Department is unavailable.")
    if any(child.parent_department_id == current_department.id and child.is_active for child in departments):
        raise AdministrationError("Reparent or deactivate active child departments first.")
    active_assignment = db.scalar(select(DepartmentMembership.membership_id).join(
        OrganizationMembership,
        (OrganizationMembership.id == DepartmentMembership.membership_id) &
        (OrganizationMembership.organization_id == DepartmentMembership.organization_id)
    ).where(DepartmentMembership.organization_id == org.id,
            DepartmentMembership.department_id == current_department.id,
            OrganizationMembership.status == "active").with_for_update())
    if active_assignment:
        raise AdministrationError("Reassign employees before deactivating this department.")
    current_department.is_active = False
    audit(db, actor, org.id, "department.deactivated", "department", current_department.id)
    db.commit()
