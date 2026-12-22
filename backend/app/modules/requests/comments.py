"""Request comment creation and requester/authorized-member listing."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.audit.service import write_audit_event
from app.modules.identity.models import User
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.models import RequestComment
from app.modules.requests.schemas import RequestCommentCreate
from app.modules.requests.visibility import (
    RequestVisibilityError,
    get_commentable_request,
    get_visible_request,
)

COMMENTABLE_STATUSES = frozenset({"DRAFT", "SUBMITTED"})


class RequestCommentError(Exception):
    """Expected comment service error safe to return from the API."""

    def __init__(self, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


def create_request_comment(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    request_id: UUID,
    payload: RequestCommentCreate,
) -> RequestComment:
    if (
        membership.organization_id != organization.id
        or membership.user_id != actor.id
        or membership.status != "active"
    ):
        raise RequestCommentError("Active organization membership is required.", status_code=403)
    try:
        request = get_commentable_request(
            db,
            organization_id=organization.id,
            membership_id=membership.id,
            request_id=request_id,
            lock=True,
        )
    except RequestVisibilityError as exc:
        raise RequestCommentError(str(exc), status_code=exc.status_code) from None
    if request is None:
        raise RequestCommentError("Request not found.", status_code=404)
    if request.status not in COMMENTABLE_STATUSES:
        raise RequestCommentError("Comments are closed for terminal requests.")

    comment = RequestComment(
        organization_id=organization.id,
        request_id=request.id,
        author_membership_id=membership.id,
        body=payload.body,
    )
    db.add(comment)
    try:
        db.flush()
        # The existing audit writer stores the comment ID as entity_id. Only the
        # parent request ID is included in allowlisted metadata; body is excluded.
        write_audit_event(
            db,
            actor,
            organization.id,
            "business_request.comment_created",
            "request_comment",
            comment.id,
            {"request_id": str(request.id)},
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise RequestCommentError("Comment creation conflicted with another operation.") from None
    return comment


def list_request_comments(
    db: Session,
    *,
    organization_id: UUID,
    membership_id: UUID,
    request_id: UUID,
    page: int,
    page_size: int,
) -> tuple[list[RequestComment], int]:
    request = get_visible_request(
        db,
        organization_id=organization_id,
        membership_id=membership_id,
        request_id=request_id,
        action="read",
    )
    if request is None:
        raise RequestCommentError("Request not found.", status_code=404)

    filters = [
        RequestComment.organization_id == organization_id,
        RequestComment.request_id == request.id,
        RequestComment.deleted_at.is_(None),
    ]
    total = db.scalar(
        select(func.count()).select_from(RequestComment).where(*filters)
    ) or 0
    items = list(
        db.scalars(
            select(RequestComment)
            .where(*filters)
            .order_by(RequestComment.created_at.asc(), RequestComment.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return items, total
