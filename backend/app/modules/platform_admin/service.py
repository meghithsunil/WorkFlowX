"""Platform-admin-only review transitions for enterprise applications."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.audit.service import write_audit_event
from app.modules.identity.models import User
from app.modules.organizations.models import Organization, OrganizationApplication
from app.modules.organizations.service import (
    OrganizationConflictError,
    provision_organization,
)
from app.modules.platform_admin.models import PlatformAdministrator


class ApplicationNotPendingError(ValueError):
    """Raised when an application has already received a decision."""


class InvalidOrganizationTransitionError(ValueError):
    """Raised when an organization status transition is not permitted."""


def list_applications(db: Session, *, status_filter: str = "PENDING"):
    return list(
        db.scalars(
            select(OrganizationApplication)
            .where(OrganizationApplication.status == status_filter)
            .order_by(OrganizationApplication.submitted_at, OrganizationApplication.id)
            .limit(100)
        )
    )


def _lock_pending_application(db: Session, application_id: UUID):
    application = db.scalar(
        select(OrganizationApplication)
        .where(OrganizationApplication.id == application_id)
        .with_for_update()
    )
    if application is None:
        return None
    if application.status != "PENDING":
        raise ApplicationNotPendingError
    return application


def approve_application(
    db: Session,
    *,
    application_id: UUID,
    reviewer: PlatformAdministrator,
) -> OrganizationApplication | None:
    try:
        application = _lock_pending_application(db, application_id)
        if application is None:
            return None
        owner = db.get(User, application.applicant_user_id)
        if owner is None or not owner.is_active:
            raise OrganizationConflictError

        organization, _membership = provision_organization(
            db,
            owner=owner,
            name=application.company_name,
            company_email=application.company_email,
            company_phone=application.company_phone,
            website=application.website,
            registration_mode="enterprise",
        )
        application.status = "APPROVED"
        application.reviewed_at = datetime.now(UTC)
        application.reviewed_by_platform_admin_id = reviewer.id
        application.organization = organization
        db.commit()
        db.refresh(application)
        return application
    except IntegrityError as exc:
        db.rollback()
        raise OrganizationConflictError from exc
    except Exception:
        db.rollback()
        raise


def list_organizations(
    db: Session,
    *,
    status_filter: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Organization], int]:
    statement = select(Organization)
    count_stmt = select(func.count()).select_from(Organization)
    if status_filter is not None:
        statement = statement.where(Organization.status == status_filter)
        count_stmt = count_stmt.where(Organization.status == status_filter)
    items = list(
        db.scalars(
            statement.order_by(Organization.created_at.desc(), Organization.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    total = int(db.scalar(count_stmt) or 0)
    return items, total


def activate_organization(
    db: Session,
    *,
    organization_id: UUID,
    actor: User,
) -> Organization | None:
    try:
        organization = db.scalar(
            select(Organization)
            .where(Organization.id == organization_id)
            .with_for_update()
        )
        if organization is None:
            return None
        if organization.status not in {"pending_verification", "suspended"}:
            raise InvalidOrganizationTransitionError(
                f"Cannot activate organization from status '{organization.status}'."
            )
        previous_status = organization.status
        organization.status = "active"
        organization.is_active = True
        write_audit_event(
            db,
            actor,
            organization.id,
            "platform.organization.activated",
            "organization",
            organization.id,
            {"status": f"{previous_status}->active"},
        )
        db.commit()
        db.refresh(organization)
        return organization
    except Exception:
        db.rollback()
        raise


def suspend_organization(
    db: Session,
    *,
    organization_id: UUID,
    actor: User,
) -> Organization | None:
    try:
        organization = db.scalar(
            select(Organization)
            .where(Organization.id == organization_id)
            .with_for_update()
        )
        if organization is None:
            return None
        if organization.status != "active":
            raise InvalidOrganizationTransitionError(
                f"Cannot suspend organization from status '{organization.status}'."
            )
        organization.status = "suspended"
        organization.is_active = False
        write_audit_event(
            db,
            actor,
            organization.id,
            "platform.organization.suspended",
            "organization",
            organization.id,
            {"status": "active->suspended"},
        )
        db.commit()
        db.refresh(organization)
        return organization
    except Exception:
        db.rollback()
        raise


def reject_application(
    db: Session,
    *,
    application_id: UUID,
    reviewer: PlatformAdministrator,
    reason: str,
) -> OrganizationApplication | None:
    try:
        application = _lock_pending_application(db, application_id)
        if application is None:
            return None
        normalized_reason = reason.strip()
        if not normalized_reason:
            raise ValueError("A rejection reason is required.")
        application.status = "REJECTED"
        application.reviewed_at = datetime.now(UTC)
        application.reviewed_by_platform_admin_id = reviewer.id
        application.rejection_reason = normalized_reason
        db.commit()
        db.refresh(application)
        return application
    except Exception:
        db.rollback()
        raise


def list_organizations(
    db: Session,
    *,
    status_filter: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Organization], int]:
    statement = select(Organization)
    count_stmt = select(func.count()).select_from(Organization)
    if status_filter is not None:
        statement = statement.where(Organization.status == status_filter)
        count_stmt = count_stmt.where(Organization.status == status_filter)
    items = list(
        db.scalars(
            statement.order_by(Organization.created_at.desc(), Organization.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    total = int(db.scalar(count_stmt) or 0)
    return items, total


def activate_organization(
    db: Session,
    *,
    organization_id: UUID,
    actor: User,
) -> Organization | None:
    try:
        organization = db.scalar(
            select(Organization)
            .where(Organization.id == organization_id)
            .with_for_update()
        )
        if organization is None:
            return None
        if organization.status not in {"pending_verification", "suspended"}:
            raise InvalidOrganizationTransitionError(
                f"Cannot activate organization from status '{organization.status}'."
            )
        previous_status = organization.status
        organization.status = "active"
        organization.is_active = True
        write_audit_event(
            db,
            actor,
            organization.id,
            "platform.organization.activated",
            "organization",
            organization.id,
            {"status": f"{previous_status}->active"},
        )
        db.commit()
        db.refresh(organization)
        return organization
    except Exception:
        db.rollback()
        raise


def suspend_organization(
    db: Session,
    *,
    organization_id: UUID,
    actor: User,
) -> Organization | None:
    try:
        organization = db.scalar(
            select(Organization)
            .where(Organization.id == organization_id)
            .with_for_update()
        )
        if organization is None:
            return None
        if organization.status != "active":
            raise InvalidOrganizationTransitionError(
                f"Cannot suspend organization from status '{organization.status}'."
            )
        organization.status = "suspended"
        organization.is_active = False
        write_audit_event(
            db,
            actor,
            organization.id,
            "platform.organization.suspended",
            "organization",
            organization.id,
            {"status": "active->suspended"},
        )
        db.commit()
        db.refresh(organization)
        return organization
    except Exception:
        db.rollback()
        raise
