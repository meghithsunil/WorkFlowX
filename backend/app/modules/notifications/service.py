"""Tenant-scoped in-app notification service."""

from __future__ import annotations

from typing import Iterable
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.database.types import utc_now
from app.modules.notifications.models import NOTIFICATION_EVENT_TYPES, Notification
from app.modules.organizations.models import OrganizationMembership

TITLE_MAX_LENGTH = 150
MESSAGE_MAX_LENGTH = 500


class NotificationServiceError(Exception):
    """Expected notification service error safe to surface to API callers."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _bounded_text(value: str, limit: int) -> str:
    cleaned = " ".join(value.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3].rstrip() + "..."


def create_notifications(
    db: Session,
    *,
    organization_id: UUID,
    recipient_membership_ids: Iterable[UUID],
    event_type: str,
    title: str,
    message: str,
    request_id: UUID | None = None,
    task_id: UUID | None = None,
) -> list[Notification]:
    """Queue in-app notifications in the caller's active transaction."""
    if event_type not in NOTIFICATION_EVENT_TYPES:
        raise NotificationServiceError("Unsupported notification event type.", status_code=422)

    unique_recipients = list(dict.fromkeys(recipient_membership_ids))
    if not unique_recipients:
        return []

    valid_ids = set(
        db.scalars(
            select(OrganizationMembership.id).where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.id.in_(unique_recipients),
            )
        ).all()
    )
    if valid_ids != set(unique_recipients):
        raise NotificationServiceError(
            "One or more notification recipients do not belong to the organization.",
            status_code=403,
        )

    safe_title = _bounded_text(title, TITLE_MAX_LENGTH)
    safe_message = _bounded_text(message, MESSAGE_MAX_LENGTH)
    if not safe_title or not safe_message:
        raise NotificationServiceError("Notification title and message must not be blank.", status_code=422)

    now = utc_now()
    records = [
        Notification(
            organization_id=organization_id,
            recipient_membership_id=membership_id,
            event_type=event_type,
            request_id=request_id,
            task_id=task_id,
            title=safe_title,
            message=safe_message,
            read_at=None,
            created_at=now,
        )
        for membership_id in unique_recipients
    ]
    db.add_all(records)
    return records


def count_unread_notifications(
    db: Session, *, organization_id: UUID, recipient_membership_id: UUID
) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.organization_id == organization_id,
                Notification.recipient_membership_id == recipient_membership_id,
                Notification.read_at.is_(None),
            )
        )
        or 0
    )


def list_notifications(
    db: Session,
    *,
    organization_id: UUID,
    recipient_membership_id: UUID,
    unread_only: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Notification], int, int]:
    base_filter = [
        Notification.organization_id == organization_id,
        Notification.recipient_membership_id == recipient_membership_id,
    ]
    if unread_only:
        base_filter.append(Notification.read_at.is_(None))

    items = list(
        db.scalars(
            select(Notification)
            .where(*base_filter)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    total = int(
        db.scalar(select(func.count()).select_from(Notification).where(*base_filter)) or 0
    )
    unread_count = count_unread_notifications(
        db, organization_id=organization_id, recipient_membership_id=recipient_membership_id
    )
    return items, total, unread_count


def mark_notification_read(
    db: Session,
    *,
    organization_id: UUID,
    recipient_membership_id: UUID,
    notification_id: UUID,
) -> Notification:
    notification = db.scalar(
        select(Notification).where(
            Notification.organization_id == organization_id,
            Notification.recipient_membership_id == recipient_membership_id,
            Notification.id == notification_id,
        )
    )
    if notification is None:
        raise NotificationServiceError("Notification not found.", status_code=404)
    if notification.read_at is None:
        notification.read_at = utc_now()
        db.commit()
        db.refresh(notification)
    return notification


def mark_all_notifications_read(
    db: Session,
    *,
    organization_id: UUID,
    recipient_membership_id: UUID,
) -> int:
    now = utc_now()
    result = db.execute(
        update(Notification)
        .where(
            Notification.organization_id == organization_id,
            Notification.recipient_membership_id == recipient_membership_id,
            Notification.read_at.is_(None),
        )
        .values(read_at=now)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return int(result.rowcount or 0)
