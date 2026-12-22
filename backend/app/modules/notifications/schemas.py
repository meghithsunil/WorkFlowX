"""Allowlisted API schemas for tenant-scoped in-app notifications."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    event_type: Literal[
        "APPROVAL_TASK_ASSIGNED",
        "REQUEST_APPROVED",
        "REQUEST_REJECTED",
        "REQUEST_WITHDRAWN",
        "REQUEST_CANCELLED",
    ]
    request_id: UUID | None
    task_id: UUID | None
    title: str
    message: str
    read_at: datetime | None
    created_at: datetime


class NotificationPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[NotificationRead]
    total: int
    unread_count: int
    page: int
    page_size: int


class NotificationUnreadCount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unread_count: int


class NotificationReadAllResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    marked_read: int
    unread_count: int
