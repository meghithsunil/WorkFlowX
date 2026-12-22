"""Employee-facing catalog of active request forms."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.modules.requests.models import RequestTemplate, RequestTemplateVersion, RequestType


def list_available_request_types(db: Session, *, organization_id: UUID) -> list[RequestType]:
    """List all active request types in the caller's tenant."""
    return list(
        db.scalars(
            select(RequestType)
            .where(
                RequestType.organization_id == organization_id,
                RequestType.is_active.is_(True),
            )
            .order_by(RequestType.name, RequestType.id)
        ).all()
    )


def list_available_templates(
    db: Session, *, organization_id: UUID, request_type_id: UUID | None = None
) -> list[RequestTemplate]:
    """List active tenant templates that have a published version."""
    has_published_version = exists(
        select(1).where(
            RequestTemplateVersion.organization_id == RequestTemplate.organization_id,
            RequestTemplateVersion.template_id == RequestTemplate.id,
            RequestTemplateVersion.status == "PUBLISHED",
        )
    )
    statement = (
        select(RequestTemplate)
        .join(
            RequestType,
            (RequestType.organization_id == RequestTemplate.organization_id)
            & (RequestType.id == RequestTemplate.request_type_id),
        )
        .where(
            RequestTemplate.organization_id == organization_id,
            RequestTemplate.is_active.is_(True),
            RequestType.is_active.is_(True),
            has_published_version,
        )
    )
    if request_type_id is not None:
        statement = statement.where(RequestTemplate.request_type_id == request_type_id)
    return list(db.scalars(statement.order_by(RequestTemplate.name, RequestTemplate.id)).all())


def list_published_versions(
    db: Session, *, organization_id: UUID, template_id: UUID
) -> list[RequestTemplateVersion]:
    """Return published versions only when the template and type are active."""
    return list(
        db.scalars(
            select(RequestTemplateVersion)
            .join(
                RequestTemplate,
                (RequestTemplate.organization_id == RequestTemplateVersion.organization_id)
                & (RequestTemplate.id == RequestTemplateVersion.template_id),
            )
            .join(
                RequestType,
                (RequestType.organization_id == RequestTemplate.organization_id)
                & (RequestType.id == RequestTemplate.request_type_id),
            )
            .where(
                RequestTemplateVersion.organization_id == organization_id,
                RequestTemplateVersion.template_id == template_id,
                RequestTemplateVersion.status == "PUBLISHED",
                RequestTemplate.is_active.is_(True),
                RequestType.is_active.is_(True),
            )
            .order_by(RequestTemplateVersion.version_number.desc())
        ).all()
    )
