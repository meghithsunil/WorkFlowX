"""Organization-scoped request type and template management API."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.identity.dependencies import CurrentUser
from app.modules.organizations.context import require_permission
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.schemas import (
    RequestTemplateCreate,
    RequestTemplateRead,
    RequestTemplateUpdate,
    RequestTypeCreate,
    RequestTypeRead,
    RequestTypeUpdate,
    TemplateVersionDraftCreate,
    TemplateVersionDraftUpdate,
    TemplateVersionPublishRequest,
    TemplateVersionRead,
)
from app.modules.requests.service import (
    RequestManagementError,
    create_request_template,
    create_request_type,
    create_template_draft,
    get_request_template,
    get_request_type,
    list_request_templates,
    list_request_types,
    list_template_versions,
    publish_template_draft,
    update_request_template,
    update_request_type,
    update_template_draft,
)

router = APIRouter(tags=["request management"])
DatabaseSession = Annotated[Session, Depends(get_db)]
TypeManagerContext = Annotated[
    tuple[Organization, OrganizationMembership],
    Depends(require_permission("request_types.manage")),
]
TemplateManagerContext = Annotated[
    tuple[Organization, OrganizationMembership],
    Depends(require_permission("request_templates.manage")),
]


def _raise_management_error(exc: RequestManagementError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@router.post(
    "/organization/request-types",
    response_model=RequestTypeRead,
    status_code=status.HTTP_201_CREATED,
)
def create_type(
    payload: RequestTypeCreate,
    user: CurrentUser,
    db: DatabaseSession,
    context: TypeManagerContext,
) -> RequestTypeRead:
    organization, _ = context
    try:
        item = create_request_type(db, organization=organization, actor=user, payload=payload)
    except RequestManagementError as exc:
        _raise_management_error(exc)
    return RequestTypeRead.model_validate(item)


@router.get("/organization/request-types", response_model=list[RequestTypeRead])
def get_types(
    db: DatabaseSession,
    context: TypeManagerContext,
    include_inactive: Annotated[bool, Query()] = False,
) -> list[RequestTypeRead]:
    organization, _ = context
    return [
        RequestTypeRead.model_validate(item)
        for item in list_request_types(
            db, organization_id=organization.id, include_inactive=include_inactive
        )
    ]


@router.get("/organization/request-types/{request_type_id}", response_model=RequestTypeRead)
def get_type(
    request_type_id: UUID, db: DatabaseSession, context: TypeManagerContext
) -> RequestTypeRead:
    organization, _ = context
    item = get_request_type(db, organization_id=organization.id, request_type_id=request_type_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Request type not found.")
    return RequestTypeRead.model_validate(item)


@router.patch("/organization/request-types/{request_type_id}", response_model=RequestTypeRead)
def patch_type(
    request_type_id: UUID,
    payload: RequestTypeUpdate,
    user: CurrentUser,
    db: DatabaseSession,
    context: TypeManagerContext,
) -> RequestTypeRead:
    organization, _ = context
    try:
        item = update_request_type(
            db,
            organization=organization,
            actor=user,
            request_type_id=request_type_id,
            payload=payload,
        )
    except RequestManagementError as exc:
        _raise_management_error(exc)
    return RequestTypeRead.model_validate(item)


@router.post(
    "/organization/request-types/{request_type_id}/templates",
    response_model=RequestTemplateRead,
    status_code=status.HTTP_201_CREATED,
)
def create_template(
    request_type_id: UUID,
    payload: RequestTemplateCreate,
    user: CurrentUser,
    db: DatabaseSession,
    context: TemplateManagerContext,
) -> RequestTemplateRead:
    organization, _ = context
    if payload.request_type_id != request_type_id:
        raise HTTPException(status_code=422, detail="Request type path and payload must match.")
    try:
        item = create_request_template(
            db, organization=organization, actor=user, payload=payload
        )
    except RequestManagementError as exc:
        _raise_management_error(exc)
    return RequestTemplateRead.model_validate(item)


@router.get("/organization/request-templates", response_model=list[RequestTemplateRead])
def get_templates(
    db: DatabaseSession,
    context: TemplateManagerContext,
    request_type_id: UUID | None = None,
    include_inactive: Annotated[bool, Query()] = False,
) -> list[RequestTemplateRead]:
    organization, _ = context
    return [
        RequestTemplateRead.model_validate(item)
        for item in list_request_templates(
            db,
            organization_id=organization.id,
            request_type_id=request_type_id,
            include_inactive=include_inactive,
        )
    ]


@router.get("/organization/request-templates/{template_id}", response_model=RequestTemplateRead)
def get_template(
    template_id: UUID, db: DatabaseSession, context: TemplateManagerContext
) -> RequestTemplateRead:
    organization, _ = context
    item = get_request_template(db, organization_id=organization.id, template_id=template_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Request template not found.")
    return RequestTemplateRead.model_validate(item)


@router.patch("/organization/request-templates/{template_id}", response_model=RequestTemplateRead)
def patch_template(
    template_id: UUID,
    payload: RequestTemplateUpdate,
    user: CurrentUser,
    db: DatabaseSession,
    context: TemplateManagerContext,
) -> RequestTemplateRead:
    organization, _ = context
    try:
        item = update_request_template(
            db,
            organization=organization,
            actor=user,
            template_id=template_id,
            payload=payload,
        )
    except RequestManagementError as exc:
        _raise_management_error(exc)
    return RequestTemplateRead.model_validate(item)


@router.get(
    "/organization/request-templates/{template_id}/versions",
    response_model=list[TemplateVersionRead],
)
def get_versions(
    template_id: UUID, db: DatabaseSession, context: TemplateManagerContext
) -> list[TemplateVersionRead]:
    organization, _ = context
    try:
        items = list_template_versions(db, organization_id=organization.id, template_id=template_id)
    except RequestManagementError as exc:
        _raise_management_error(exc)
    return [TemplateVersionRead.model_validate(item) for item in items]


@router.post(
    "/organization/request-templates/{template_id}/versions",
    response_model=TemplateVersionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_version_draft(
    template_id: UUID,
    payload: TemplateVersionDraftCreate,
    user: CurrentUser,
    db: DatabaseSession,
    context: TemplateManagerContext,
) -> TemplateVersionRead:
    organization, membership = context
    try:
        item = create_template_draft(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            template_id=template_id,
            payload=payload,
        )
    except RequestManagementError as exc:
        _raise_management_error(exc)
    return TemplateVersionRead.model_validate(item)


@router.patch(
    "/organization/request-templates/{template_id}/versions/{version_id}",
    response_model=TemplateVersionRead,
)
def patch_version_draft(
    template_id: UUID,
    version_id: UUID,
    payload: TemplateVersionDraftUpdate,
    user: CurrentUser,
    db: DatabaseSession,
    context: TemplateManagerContext,
) -> TemplateVersionRead:
    organization, _ = context
    try:
        item = update_template_draft(
            db,
            organization=organization,
            actor=user,
            template_id=template_id,
            version_id=version_id,
            payload=payload,
        )
    except RequestManagementError as exc:
        _raise_management_error(exc)
    return TemplateVersionRead.model_validate(item)


@router.post(
    "/organization/request-templates/{template_id}/versions/{version_id}/publish",
    response_model=TemplateVersionRead,
)
def publish_version(
    template_id: UUID,
    version_id: UUID,
    _payload: TemplateVersionPublishRequest,
    user: CurrentUser,
    db: DatabaseSession,
    context: TemplateManagerContext,
) -> TemplateVersionRead:
    organization, _ = context
    try:
        item = publish_template_draft(
            db,
            organization=organization,
            actor=user,
            template_id=template_id,
            version_id=version_id,
        )
    except RequestManagementError as exc:
        _raise_management_error(exc)
    return TemplateVersionRead.model_validate(item)
