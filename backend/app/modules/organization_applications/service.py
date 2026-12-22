"""Submission and applicant access for enterprise organization applications."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.identity.models import User
from app.modules.organizations.models import Organization, OrganizationApplication
from app.modules.organizations.service import normalize_company_email


class DuplicateApplicationError(ValueError):
    """Raised when an organization or pending application already exists."""


def submit_application(
    db: Session,
    *,
    applicant: User,
    company_name: str,
    company_email: str,
    company_phone: str | None,
    website: str | None,
) -> OrganizationApplication:
    normalized_email = normalize_company_email(company_email)
    existing_org = db.scalar(
        select(Organization.id).where(Organization.company_email == normalized_email)
    )
    existing_application = db.scalar(
        select(OrganizationApplication.id).where(
            OrganizationApplication.pending_company_email == normalized_email
        )
    )
    if existing_org is not None or existing_application is not None:
        raise DuplicateApplicationError

    application = OrganizationApplication(
        company_name=company_name.strip(),
        company_email=normalized_email,
        company_phone=company_phone.strip() if company_phone else None,
        website=str(website) if website else None,
        applicant_user_id=applicant.id,
        applicant_name=applicant.display_name,
        applicant_email=applicant.email,
        status="PENDING",
    )
    db.add(application)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateApplicationError from exc
    except Exception:
        db.rollback()
        raise
    db.refresh(application)
    return application


def get_applicant_application(
    db: Session, *, application_id: UUID, applicant_user_id: UUID
) -> OrganizationApplication | None:
    return db.scalar(
        select(OrganizationApplication).where(
            OrganizationApplication.id == application_id,
            OrganizationApplication.applicant_user_id == applicant_user_id,
        )
    )
