"""Request comment API endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.identity.dependencies import CurrentUser
from app.modules.organizations.context import require_active_context
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.comments import (
    RequestCommentError,
    create_request_comment,
    list_request_comments,
)
from app.modules.requests.schemas import (
    RequestCommentCreate,
    RequestCommentPage,
    RequestCommentRead,
)

router = APIRouter(
    prefix="/organization/requests/{request_id}/comments",
    tags=["request comments"],
)
DatabaseSession = Annotated[Session, Depends(get_db)]
ActiveContext = Annotated[
    tuple[Organization, OrganizationMembership], Depends(require_active_context)
]


def _raise_comment_error(exc: RequestCommentError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@router.post("", response_model=RequestCommentRead, status_code=status.HTTP_201_CREATED)
def create_comment(
    request_id: UUID,
    payload: RequestCommentCreate,
    user: CurrentUser,
    db: DatabaseSession,
    context: ActiveContext,
) -> RequestCommentRead:
    organization, membership = context
    try:
        comment = create_request_comment(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            request_id=request_id,
            payload=payload,
        )
    except RequestCommentError as exc:
        _raise_comment_error(exc)
    return RequestCommentRead.model_validate(comment)


@router.get("", response_model=RequestCommentPage)
def get_comments(
    request_id: UUID,
    db: DatabaseSession,
    context: ActiveContext,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RequestCommentPage:
    organization, membership = context
    try:
        comments, total = list_request_comments(
            db,
            organization_id=organization.id,
            membership_id=membership.id,
            request_id=request_id,
            page=page,
            page_size=page_size,
        )
    except RequestCommentError as exc:
        _raise_comment_error(exc)
    return RequestCommentPage(
        items=[RequestCommentRead.model_validate(comment) for comment in comments],
        total=total,
        page=page,
        page_size=page_size,
    )
