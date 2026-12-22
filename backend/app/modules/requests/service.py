"""Tenant-scoped request type and template management use cases."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.audit.service import write_audit_event
from app.modules.identity.models import User
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.models import RequestTemplate, RequestTemplateVersion, RequestType
from app.modules.requests.schemas import (
    RequestTemplateCreate,
    RequestTemplateUpdate,
    RequestTypeCreate,
    RequestTypeUpdate,
    TemplateVersionDraftCreate,
    TemplateVersionDraftUpdate,
)
from app.modules.requests.validation import (
    FormDefinitionValidationError,
    validate_form_definition,
)


class RequestManagementError(Exception):
    """Expected request-management conflict or unavailable resource."""

    def __init__(self, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


def _record_audit(
    db: Session,
    *,
    actor: User,
    organization: Organization,
    action: str,
    entity_type: str,
    entity_id: UUID,
    status: str | None = None,
) -> None:
    metadata = {"status": status} if status else None
    write_audit_event(
        db,
        actor,
        organization.id,
        action,
        entity_type,
        entity_id,
        metadata,
    )


def _commit(db: Session, message: str) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise RequestManagementError(message) from None


def _flush(db: Session, message: str) -> None:
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise RequestManagementError(message) from None


def create_request_type(
    db: Session,
    *,
    organization: Organization,
    actor: User,
    payload: RequestTypeCreate,
) -> RequestType:
    item = RequestType(
        organization_id=organization.id,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        is_active=True,
        approval_required=payload.approval_required,
    )
    db.add(item)
    _flush(db, "A request type with this code already exists in the organization.")
    _record_audit(
        db,
        actor=actor,
        organization=organization,
        action="request_type.created",
        entity_type="request_type",
        entity_id=item.id,
    )
    _commit(db, "A request type with this code already exists in the organization.")
    return item


def list_request_types(
    db: Session, *, organization_id: UUID, include_inactive: bool = False
) -> list[RequestType]:
    statement = select(RequestType).where(RequestType.organization_id == organization_id)
    if not include_inactive:
        statement = statement.where(RequestType.is_active.is_(True))
    return list(db.scalars(statement.order_by(RequestType.name, RequestType.id)).all())


def get_request_type(
    db: Session, *, organization_id: UUID, request_type_id: UUID
) -> RequestType | None:
    return db.scalar(
        select(RequestType).where(
            RequestType.organization_id == organization_id,
            RequestType.id == request_type_id,
        )
    )


def update_request_type(
    db: Session,
    *,
    organization: Organization,
    actor: User,
    request_type_id: UUID,
    payload: RequestTypeUpdate,
) -> RequestType:
    item = get_request_type(db, organization_id=organization.id, request_type_id=request_type_id)
    if item is None:
        raise RequestManagementError("Request type not found.", status_code=404)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(item, key, value)
    _flush(db, "Request type update conflicts with an existing organization record.")
    _record_audit(
        db,
        actor=actor,
        organization=organization,
        action="request_type.updated",
        entity_type="request_type",
        entity_id=item.id,
        status="inactive" if not item.is_active else None,
    )
    _commit(db, "Request type update conflicts with an existing organization record.")
    return item


def create_request_template(
    db: Session,
    *,
    organization: Organization,
    actor: User,
    payload: RequestTemplateCreate,
) -> RequestTemplate:
    request_type = get_request_type(
        db, organization_id=organization.id, request_type_id=payload.request_type_id
    )
    if request_type is None:
        raise RequestManagementError("Request type not found.", status_code=404)
    if not request_type.is_active:
        raise RequestManagementError("An inactive request type cannot receive templates.")
    item = RequestTemplate(
        organization_id=organization.id,
        request_type_id=request_type.id,
        slug=payload.slug,
        name=payload.name,
        description=payload.description,
        is_active=True,
    )
    db.add(item)
    _flush(db, "A template with this slug already exists under the request type.")
    _record_audit(
        db,
        actor=actor,
        organization=organization,
        action="request_template.created",
        entity_type="request_template",
        entity_id=item.id,
    )
    _commit(db, "A template with this slug already exists under the request type.")
    return item


def list_request_templates(
    db: Session,
    *,
    organization_id: UUID,
    request_type_id: UUID | None = None,
    include_inactive: bool = False,
) -> list[RequestTemplate]:
    statement = (
        select(RequestTemplate)
        .join(
            RequestType,
            (RequestType.organization_id == RequestTemplate.organization_id)
            & (RequestType.id == RequestTemplate.request_type_id),
        )
        .where(RequestTemplate.organization_id == organization_id)
    )
    if request_type_id is not None:
        statement = statement.where(RequestTemplate.request_type_id == request_type_id)
    if not include_inactive:
        statement = statement.where(
            RequestTemplate.is_active.is_(True), RequestType.is_active.is_(True)
        )
    return list(db.scalars(statement.order_by(RequestTemplate.name, RequestTemplate.id)).all())


def get_request_template(
    db: Session, *, organization_id: UUID, template_id: UUID
) -> RequestTemplate | None:
    return db.scalar(
        select(RequestTemplate).where(
            RequestTemplate.organization_id == organization_id,
            RequestTemplate.id == template_id,
        )
    )


def update_request_template(
    db: Session,
    *,
    organization: Organization,
    actor: User,
    template_id: UUID,
    payload: RequestTemplateUpdate,
) -> RequestTemplate:
    item = get_request_template(db, organization_id=organization.id, template_id=template_id)
    if item is None:
        raise RequestManagementError("Request template not found.", status_code=404)
    changes = payload.model_dump(exclude_unset=True)
    if "request_type_id" in changes:
        target_type = get_request_type(
            db, organization_id=organization.id, request_type_id=changes["request_type_id"]
        )
        if target_type is None:
            raise RequestManagementError("Request type not found.", status_code=404)
        if not target_type.is_active:
            raise RequestManagementError("An inactive request type cannot own an active template.")
    else:
        target_type = get_request_type(
            db, organization_id=organization.id, request_type_id=item.request_type_id
        )
    if changes.get("is_active", item.is_active) and (target_type is None or not target_type.is_active):
        raise RequestManagementError("An active template requires an active request type.")
    for key, value in changes.items():
        setattr(item, key, value)
    _flush(db, "Request template update conflicts with an existing organization record.")
    _record_audit(
        db,
        actor=actor,
        organization=organization,
        action="request_template.updated",
        entity_type="request_template",
        entity_id=item.id,
        status="inactive" if not item.is_active else None,
    )
    _commit(db, "Request template update conflicts with an existing organization record.")
    return item


def list_template_versions(
    db: Session, *, organization_id: UUID, template_id: UUID
) -> list[RequestTemplateVersion]:
    if get_request_template(db, organization_id=organization_id, template_id=template_id) is None:
        raise RequestManagementError("Request template not found.", status_code=404)
    statement = (
        select(RequestTemplateVersion)
        .where(
            RequestTemplateVersion.organization_id == organization_id,
            RequestTemplateVersion.template_id == template_id,
        )
        .order_by(RequestTemplateVersion.version_number)
    )
    return list(db.scalars(statement).all())


def create_template_draft(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    template_id: UUID,
    payload: TemplateVersionDraftCreate,
) -> RequestTemplateVersion:
    template = get_request_template(db, organization_id=organization.id, template_id=template_id)
    if template is None:
        raise RequestManagementError("Request template not found.", status_code=404)
    if not template.is_active:
        raise RequestManagementError("An inactive request template cannot receive drafts.")
    request_type = get_request_type(
        db, organization_id=organization.id, request_type_id=template.request_type_id
    )
    if request_type is None or not request_type.is_active:
        raise RequestManagementError("An active request type is required to create a template draft.")
    try:
        definition = validate_form_definition(payload.form_definition)
    except FormDefinitionValidationError as exc:
        raise RequestManagementError(str(exc), status_code=422) from None
    # Serialize through Pydantic so the JSON document is stable and JSON-compatible.
    form_document = definition.model_dump(mode="json")
    latest = db.scalar(
        select(func.max(RequestTemplateVersion.version_number)).where(
            RequestTemplateVersion.organization_id == organization.id,
            RequestTemplateVersion.template_id == template.id,
        )
    )
    item = RequestTemplateVersion(
        organization_id=organization.id,
        template_id=template.id,
        version_number=(latest or 0) + 1,
        definition_version=1,
        form_definition=form_document,
        ui_schema=payload.ui_schema,
        status="DRAFT",
        published_at=None,
        created_by_membership_id=membership.id,
    )
    db.add(item)
    _flush(db, "A concurrent template-version creation conflicted; retry the operation.")
    _record_audit(
        db,
        actor=actor,
        organization=organization,
        action="request_template_version.draft_created",
        entity_type="request_template_version",
        entity_id=item.id,
        status="DRAFT",
    )
    _commit(db, "A concurrent template-version creation conflicted; retry the operation.")
    return item


def update_template_draft(
    db: Session,
    *,
    organization: Organization,
    actor: User,
    template_id: UUID,
    version_id: UUID,
    payload: TemplateVersionDraftUpdate,
) -> RequestTemplateVersion:
    item = db.scalar(
        select(RequestTemplateVersion).where(
            RequestTemplateVersion.organization_id == organization.id,
            RequestTemplateVersion.template_id == template_id,
            RequestTemplateVersion.id == version_id,
        ).with_for_update()
    )
    if item is None:
        raise RequestManagementError("Template version not found.", status_code=404)
    if item.status != "DRAFT" or item.published_at is not None:
        raise RequestManagementError("Published template versions are immutable.")
    changes = payload.model_dump(exclude_unset=True)
    if "form_definition" in changes:
        try:
            definition = validate_form_definition(changes["form_definition"])
        except FormDefinitionValidationError as exc:
            raise RequestManagementError(str(exc), status_code=422) from None
        changes["form_definition"] = definition.model_dump(mode="json")
    for key, value in changes.items():
        setattr(item, key, value)
    _flush(db, "Template draft update conflicts with an existing record.")
    _record_audit(
        db,
        actor=actor,
        organization=organization,
        action="request_template_version.draft_updated",
        entity_type="request_template_version",
        entity_id=item.id,
        status="DRAFT",
    )
    _commit(db, "Template draft update conflicts with an existing record.")
    return item


def publish_template_draft(
    db: Session,
    *,
    organization: Organization,
    actor: User,
    template_id: UUID,
    version_id: UUID,
) -> RequestTemplateVersion:
    # Lock the tenant-scoped version row so concurrent publication attempts serialize.
    item = db.scalar(
        select(RequestTemplateVersion)
        .where(
            RequestTemplateVersion.organization_id == organization.id,
            RequestTemplateVersion.template_id == template_id,
            RequestTemplateVersion.id == version_id,
        )
        .with_for_update()
    )
    if item is None:
        raise RequestManagementError("Template version not found.", status_code=404)
    if item.status != "DRAFT" or item.published_at is not None:
        raise RequestManagementError("Only unpublished draft versions can be published.")
    template = get_request_template(db, organization_id=organization.id, template_id=template_id)
    if template is None:
        raise RequestManagementError("Request template not found.", status_code=404)
    request_type = get_request_type(
        db, organization_id=organization.id, request_type_id=template.request_type_id
    )
    if not template.is_active or request_type is None or not request_type.is_active:
        raise RequestManagementError("Only active templates under active request types can be published.")
    try:
        validate_form_definition(item.form_definition, require_fields=True)
    except FormDefinitionValidationError as exc:
        raise RequestManagementError(str(exc), status_code=422) from None
    item.status = "PUBLISHED"
    item.published_at = datetime.now(timezone.utc)
    _flush(db, "Template version publication conflicted with another operation.")
    _record_audit(
        db,
        actor=actor,
        organization=organization,
        action="request_template_version.published",
        entity_type="request_template_version",
        entity_id=item.id,
        status="PUBLISHED",
    )
    _commit(db, "Template version publication conflicted with another operation.")
    return item
