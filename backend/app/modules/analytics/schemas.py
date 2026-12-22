"""Pydantic response schemas for organization and platform analytics."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class DailyCount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: str
    count: int


class DepartmentRequestCount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: UUID | None
    department_name: str
    total: int
    pending: int
    approved: int
    rejected: int


class ApprovalSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pending: int
    approved: int
    rejected: int
    cancelled: int
    avg_turnaround_hours: float | None


class OrganizationResourceCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    members: int | None = None
    active_departments: int | None = None
    roles: int | None = None
    workflows: int | None = None
    templates: int | None = None


class OrganizationAnalyticsSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: Literal[7, 30, 90]
    scope: Literal["organization", "department", "self"]
    total_requests: int
    requests_by_status: dict[str, int]
    daily_request_trend: list[DailyCount]
    approval_summary: ApprovalSummary | None
    department_breakdown: list[DepartmentRequestCount]
    org_counts: OrganizationResourceCounts
    avg_resolution_hours: float | None
    avg_approval_turnaround_hours: float | None


class AuditEventSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    organization_id: UUID | None
    action: str
    entity_type: str
    entity_id: str | None
    metadata: dict[str, str | int | bool]
    created_at: datetime


class PlatformAnalyticsSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: Literal[7, 30, 90]
    total_organizations: int
    organizations_by_status: dict[str, int]
    total_applications: int
    applications_by_status: dict[str, int]
    daily_organization_trend: list[DailyCount]
    recent_audit_events: list[AuditEventSummary]
