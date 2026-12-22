"""Requester-owned business-request lifecycle endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.identity.dependencies import CurrentUser
from app.modules.organizations.context import require_active_context, require_permission
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.schemas import (
    BusinessRequestCreate,
    BusinessRequestPage,
    BusinessRequestRead,
    BusinessRequestSummary,
    BusinessRequestUpdate,
    RequestStatus,
    RequestStatusHistoryRead,
)
from app.modules.requests.lifecycle import (
    RequestLifecycleError,
    cancel_request,
    create_request_draft,
    list_visible_requests,
    list_visible_status_history,
    submit_request,
    update_request_draft,
    withdraw_request,
)
from app.modules.requests.visibility import get_visible_request

router = APIRouter(prefix="/organization/requests", tags=["business requests"])
DatabaseSession = Annotated[Session, Depends(get_db)]
ActiveContext = Annotated[
    tuple[Organization, OrganizationMembership], Depends(require_active_context)
]
CancelContext = Annotated[
    tuple[Organization, OrganizationMembership], Depends(require_permission("requests.cancel"))
]


def _raise_lifecycle_error(exc: RequestLifecycleError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@router.post("", response_model=BusinessRequestRead, status_code=status.HTTP_201_CREATED)
def create_draft(
    payload: BusinessRequestCreate,
    response: Response,
    user: CurrentUser,
    db: DatabaseSession,
    context: ActiveContext,
) -> BusinessRequestRead:
    organization, membership = context
    try:
        request, created = create_request_draft(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            payload=payload,
        )
    except RequestLifecycleError as exc:
        _raise_lifecycle_error(exc)
    if not created:
        response.status_code = status.HTTP_200_OK
    return BusinessRequestRead.model_validate(request)


@router.get("", response_model=BusinessRequestPage)
def list_requests(
    db: DatabaseSession,
    context: ActiveContext,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    status_filter: RequestStatus | None = Query(default=None, alias="status"),
) -> BusinessRequestPage:
    organization, membership = context
    items, total = list_visible_requests(
        db,
        organization_id=organization.id,
        membership_id=membership.id,
        page=page,
        page_size=page_size,
        status_filter=status_filter,
    )
    return BusinessRequestPage(
        items=[BusinessRequestSummary.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{request_id}", response_model=BusinessRequestRead)
def get_request(
    request_id: UUID,
    db: DatabaseSession,
    context: ActiveContext,
) -> BusinessRequestRead:
    organization, membership = context
    request = get_visible_request(
        db,
        organization_id=organization.id,
        membership_id=membership.id,
        request_id=request_id,
        action="read",
    )
    if request is None:
        raise HTTPException(status_code=404, detail="Request not found.")
    return BusinessRequestRead.model_validate(request)


@router.patch("/{request_id}", response_model=BusinessRequestRead)
def patch_draft(
    request_id: UUID,
    payload: BusinessRequestUpdate,
    user: CurrentUser,
    db: DatabaseSession,
    context: ActiveContext,
) -> BusinessRequestRead:
    organization, membership = context
    try:
        request = update_request_draft(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            request_id=request_id,
            payload=payload,
        )
    except RequestLifecycleError as exc:
        _raise_lifecycle_error(exc)
    return BusinessRequestRead.model_validate(request)


@router.post("/{request_id}/submit", response_model=BusinessRequestRead)
def submit(
    request_id: UUID,
    user: CurrentUser,
    db: DatabaseSession,
    context: ActiveContext,
) -> BusinessRequestRead:
    organization, membership = context
    try:
        request = submit_request(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            request_id=request_id,
        )
    except RequestLifecycleError as exc:
        _raise_lifecycle_error(exc)
    return BusinessRequestRead.model_validate(request)


@router.post("/{request_id}/withdraw", response_model=BusinessRequestRead)
def withdraw(
    request_id: UUID,
    user: CurrentUser,
    db: DatabaseSession,
    context: ActiveContext,
) -> BusinessRequestRead:
    organization, membership = context
    try:
        request = withdraw_request(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            request_id=request_id,
        )
    except RequestLifecycleError as exc:
        _raise_lifecycle_error(exc)
    return BusinessRequestRead.model_validate(request)


@router.post("/{request_id}/cancel", response_model=BusinessRequestRead)
def cancel(
    request_id: UUID,
    user: CurrentUser,
    db: DatabaseSession,
    context: CancelContext,
) -> BusinessRequestRead:
    organization, membership = context
    try:
        request = cancel_request(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            request_id=request_id,
        )
    except RequestLifecycleError as exc:
        _raise_lifecycle_error(exc)
    return BusinessRequestRead.model_validate(request)


@router.get("/{request_id}/history", response_model=list[RequestStatusHistoryRead])
def status_history(
    request_id: UUID,
    db: DatabaseSession,
    context: ActiveContext,
) -> list[RequestStatusHistoryRead]:
    organization, membership = context
    try:
        rows = list_visible_status_history(
            db,
            organization_id=organization.id,
            membership_id=membership.id,
            request_id=request_id,
        )
    except RequestLifecycleError as exc:
        _raise_lifecycle_error(exc)
    return [RequestStatusHistoryRead.model_validate(row) for row in rows]
