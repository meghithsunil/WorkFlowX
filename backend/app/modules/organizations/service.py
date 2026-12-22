"""Transactional organization creation and tenant membership services."""

import re
import unicodedata
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.access.models import MembershipRole, Permission, Role, role_permissions
from app.modules.identity.models import User
from app.modules.requests.permissions import REQUEST_PERMISSION_DEFINITIONS
from app.modules.organizations.models import (
    Organization,
    OrganizationMembership,
)

APPROVAL_PERMISSION_DEFINITIONS = (
    ("approvals.approve.department", "Approve workflow tasks for assigned departments."),
    ("approvals.approve.finance", "Approve finance workflow tasks in the organization."),
)

OWNER_PERMISSION_DEFINITIONS = (
    ("organization.read", "Read organization settings and onboarding information."),
    ("organization.manage", "Manage organization settings."),
    ("organization.members.manage", "Manage organization memberships."),
    ("organization.roles.manage", "Manage organization roles and permissions."),
    ("organization.departments.manage", "Manage organization departments."),
) + REQUEST_PERMISSION_DEFINITIONS + APPROVAL_PERMISSION_DEFINITIONS


class OrganizationConflictError(ValueError):
    """Raised when the company identity already belongs to an organization."""


def normalize_company_email(email: str) -> str:
    """Use the same case-folded normalization for checks and persisted values."""
    return email.strip().casefold()


def _slug_for_company(name: str) -> str:
    normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", normalized.casefold()).strip("-") or "company"
    return f"{base[:88].rstrip('-')}-{uuid4().hex[:8]}"


def _get_or_create_permission(
    db: Session, *, code: str, description: str
) -> Permission:
    permission = db.scalar(select(Permission).where(Permission.code == code))
    if permission is not None:
        return permission

    dialect = db.get_bind().dialect.name
    values = {"code": code, "description": description}
    if dialect == "mysql":
        statement = mysql_insert(Permission).values(**values)
        statement = statement.on_duplicate_key_update(
            code=statement.inserted.code
        )
        db.execute(statement)
    elif dialect == "sqlite":
        statement = sqlite_insert(Permission).values(**values)
        db.execute(statement.on_conflict_do_nothing(index_elements=[Permission.code]))
    else:
        permission = Permission(**values)
        try:
            with db.begin_nested():
                db.add(permission)
                db.flush()
        except IntegrityError:
            pass

    permission = db.scalar(
        select(Permission)
        .where(Permission.code == code)
        .execution_options(populate_existing=True)
    )
    if permission is None:
        raise RuntimeError("Required organization permission was not provisioned.")
    return permission


def _backfill_owner_permission_definitions(
    db: Session,
    *,
    definitions: tuple[tuple[str, str], ...],
    organization_id: UUID | None = None,
) -> int:
    """Idempotently add the specified permission definitions to existing system Owner roles."""
    statement = select(Role.id).where(Role.name == "Owner", Role.is_system.is_(True))
    if organization_id is not None:
        statement = statement.where(Role.organization_id == organization_id)
    owner_ids = db.scalars(statement).all()
    permissions = [
        _get_or_create_permission(db, code=code, description=description)
        for code, description in definitions
    ]
    values = [
        {"role_id": owner_id, "permission_id": permission.id}
        for owner_id in owner_ids
        for permission in permissions
    ]
    if not values:
        return 0

    dialect = db.get_bind().dialect.name
    if dialect == "mysql":
        inserted = 0
        for offset in range(0, len(values), 500):
            statement = mysql_insert(role_permissions).values(values[offset : offset + 500])
            result = db.execute(
                statement.on_duplicate_key_update(role_id=statement.inserted.role_id)
            )
            inserted += max(result.rowcount, 0)
    elif dialect == "sqlite":
        inserted = 0
        for offset in range(0, len(values), 500):
            statement = sqlite_insert(role_permissions).values(values[offset : offset + 500])
            result = db.execute(
                statement.on_conflict_do_nothing(index_elements=["role_id", "permission_id"])
            )
            inserted += result.rowcount
    else:
        inserted = 0
        for value in values:
            try:
                with db.begin_nested():
                    db.execute(role_permissions.insert().values(**value))
                    inserted += 1
            except IntegrityError:
                pass
    db.flush()
    return max(inserted, 0)


def backfill_owner_request_permissions(
    db: Session, *, organization_id: UUID | None = None
) -> int:
    """Idempotently add Phase 5 grants to existing system Owner roles."""
    return _backfill_owner_permission_definitions(
        db,
        definitions=REQUEST_PERMISSION_DEFINITIONS,
        organization_id=organization_id,
    )


def backfill_owner_approval_permissions(
    db: Session, *, organization_id: UUID | None = None
) -> int:
    """Idempotently add workflow approval grants to existing system Owner roles."""
    return _backfill_owner_permission_definitions(
        db,
        definitions=APPROVAL_PERMISSION_DEFINITIONS,
        organization_id=organization_id,
    )


def provision_organization(
    db: Session,
    *,
    owner: User,
    name: str,
    company_email: str,
    company_phone: str | None,
    website: str | None,
    registration_mode: str,
) -> tuple[Organization, OrganizationMembership]:
    """Create the shared organization, owner membership, role, and grants.

    This function participates in the caller's transaction and never commits.
    Both self-service registration and approved enterprise applications call it.
    """
    normalized_email = normalize_company_email(company_email)
    existing = db.scalar(
        select(Organization.id).where(Organization.company_email == normalized_email)
    )
    if existing is not None:
        raise OrganizationConflictError

    organization = Organization(
        name=name.strip(),
        slug=_slug_for_company(name),
        company_email=normalized_email,
        company_phone=company_phone.strip() if company_phone else None,
        website=str(website) if website else None,
        registration_mode=registration_mode,
        status="pending_verification",
        is_active=False,
    )
    db.add(organization)
    db.flush()

    membership = OrganizationMembership(
        organization_id=organization.id,
        user_id=owner.id,
        status="active",
        title="Owner",
    )
    role = Role(
        organization_id=organization.id,
        name="Owner",
        description="Built-in organization owner role.",
        is_system=True,
    )
    role.permissions = [
        _get_or_create_permission(db, code=code, description=description)
        for code, description in OWNER_PERMISSION_DEFINITIONS
    ]
    db.add_all((membership, role))
    db.flush()
    db.add(
        MembershipRole(
            organization_id=organization.id,
            membership_id=membership.id,
            role_id=role.id,
        )
    )
    db.flush()
    return organization, membership


def create_self_service_organization(
    db: Session,
    *,
    owner: User,
    name: str,
    company_email: str,
    company_phone: str | None = None,
    website: str | None = None,
) -> tuple[Organization, OrganizationMembership]:
    """Provision a self-service company atomically for the authenticated owner."""
    try:
        result = provision_organization(
            db,
            owner=owner,
            name=name,
            company_email=company_email,
            company_phone=company_phone,
            website=website,
            registration_mode="self_service",
        )
        db.commit()
        return result
    except IntegrityError as exc:
        db.rollback()
        raise OrganizationConflictError from exc
    except Exception:
        db.rollback()
        raise


def get_member_organization(
    db: Session, *, user_id: UUID, organization_id: UUID
) -> Organization | None:
    """Return an organization only if this authenticated user has membership."""
    return db.scalar(
        select(Organization)
        .join(
            OrganizationMembership,
            OrganizationMembership.organization_id == Organization.id,
        )
        .where(
            Organization.id == organization_id,
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.status == "active",
        )
    )


def get_member_membership(
    db: Session, *, user_id: UUID, organization_id: UUID
) -> OrganizationMembership | None:
    return db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.status == "active",
        )
    )


def require_active_organization(organization: Organization) -> None:
    """Guard normal business operations until verification activates the tenant."""
    if organization.status != "active" or not organization.is_active:
        raise PermissionError("Organization is not active.")


def activate_organization_after_verification(
    db: Session, organization: Organization
) -> None:
    """Lifecycle transition for a future verification flow; no endpoint yet."""
    if organization.status != "pending_verification" or organization.is_active:
        raise ValueError("Only pending organizations can be activated.")
    organization.status = "active"
    organization.is_active = True
    organization.updated_at = datetime.now(UTC)
    db.flush()
