"""Organization-scoped in-app notification APIs."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.notifications.schemas import (
    NotificationPage,
    NotificationRead,
    NotificationReadAllResponse,
    NotificationUnreadCount,
)
from app.modules.notifications.service import (
    NotificationServiceError,
    count_unread_notifications,
    list_notifications,
    mark_all_notifications_read,
    mark_notification_read,
)
from app.modules.organizations.context import require_active_context
from app.modules.organizations.models import Organization, OrganizationMembership

router = APIRouter(prefix="/organization/notifications", tags=["notifications"])
DatabaseSession = Annotated[Session, Depends(get_db)]
ActiveContext = Annotated[
    tuple[Organization, OrganizationMembership], Depends(require_active_context)
]


@router.get("", response_model=NotificationPage)
def get_notifications(
    db: DatabaseSession,
    context: ActiveContext,
    unread_only: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> NotificationPage:
    """List the caller's tenant-scoped in-app notifications."""
    organization, membership = context
    items, total, unread_count = list_notifications(
        db,
        organization_id=organization.id,
        recipient_membership_id=membership.id,
        unread_only=unread_only,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return NotificationPage(
        items=[NotificationRead.model_validate(item) for item in items],
        total=total,
        unread_count=unread_count,
        page=page,
        page_size=page_size,
    )


@router.get("/unread-count", response_model=NotificationUnreadCount)
def get_unread_count(
    db: DatabaseSession,
    context: ActiveContext,
) -> NotificationUnreadCount:
    """Return the caller's unread notification count in the active organization."""
    organization, membership = context
    return NotificationUnreadCount(
        unread_count=count_unread_notifications(
            db,
            organization_id=organization.id,
            recipient_membership_id=membership.id,
        )
    )


@router.post("/{notification_id}/read", response_model=NotificationRead)
def read_notification(
    notification_id: UUID,
    db: DatabaseSession,
    context: ActiveContext,
) -> NotificationRead:
    """Mark one owned notification as read (idempotent)."""
    organization, membership = context
    try:
        item = mark_notification_read(
            db,
            organization_id=organization.id,
            recipient_membership_id=membership.id,
            notification_id=notification_id,
        )
    except NotificationServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
    return NotificationRead.model_validate(item)


@router.post("/read-all", response_model=NotificationReadAllResponse)
def read_all_notifications(
    db: DatabaseSession,
    context: ActiveContext,
) -> NotificationReadAllResponse:
    """Mark all unread notifications for the caller's active membership as read."""
    organization, membership = context
    marked_read = mark_all_notifications_read(
        db,
        organization_id=organization.id,
        recipient_membership_id=membership.id,
    )
    return NotificationReadAllResponse(marked_read=marked_read, unread_count=0)
