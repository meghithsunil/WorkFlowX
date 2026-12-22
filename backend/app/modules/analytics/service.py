"""Read-only analytics aggregation service with strict tenant and visibility scoping."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Iterable, Literal
from uuid import UUID

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.modules.access.models import Role
from app.modules.analytics.schemas import (
    ApprovalSummary,
    AuditEventSummary,
    DailyCount,
    DepartmentRequestCount,
    OrganizationAnalyticsSummary,
    OrganizationResourceCounts,
    PlatformAnalyticsSummary,
)
from app.modules.audit.service import ALLOWED_AUDIT_METADATA
from app.modules.organizations.models import (
    AuditEvent,
    Department,
    Organization,
    OrganizationApplication,
    OrganizationMembership,
)
from app.modules.requests.models import BusinessRequest, RequestTemplate
from app.modules.requests.visibility import (
    get_membership_permission_codes,
    request_visibility_clause,
)
from app.modules.workflows.models import (
    ApprovalTask,
    ApprovalTaskCandidate,
    WorkflowDefinition,
)

REQUEST_STATUSES = ("DRAFT", "SUBMITTED", "APPROVED", "REJECTED", "WITHDRAWN", "CANCELLED")
APPROVAL_TASK_STATUSES = ("PENDING", "APPROVED", "REJECTED", "CANCELLED")
ORGANIZATION_STATUSES = ("pending_verification", "active", "suspended")
APPLICATION_STATUSES = ("PENDING", "APPROVED", "REJECTED")
APPROVER_PERMISSION_CODES = ("approvals.approve.department", "approvals.approve.finance")


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _window_start(days: int, now: datetime) -> datetime:
    utc_now = _as_utc(now)
    start_date = utc_now.date() - timedelta(days=days - 1)
    return datetime(start_date.year, start_date.month, start_date.day, tzinfo=timezone.utc)


def _build_daily_trend(
    timestamps: Iterable[datetime], *, days: int, now: datetime
) -> list[DailyCount]:
    utc_now = _as_utc(now)
    start_date = utc_now.date() - timedelta(days=days - 1)
    counts: Counter[str] = Counter()
    for ts in timestamps:
        if ts is None:
            continue
        day_str = _as_utc(ts).date().isoformat()
        counts[day_str] += 1

    trend: list[DailyCount] = []
    for offset in range(days):
        day_key = (start_date + timedelta(days=offset)).isoformat()
        trend.append(DailyCount(date=day_key, count=counts.get(day_key, 0)))
    return trend


def _average_hours(pairs: Iterable[tuple[datetime | None, datetime | None]]) -> float | None:
    durations: list[float] = []
    for start, end in pairs:
        if start is None or end is None:
            continue
        delta_seconds = (_as_utc(end) - _as_utc(start)).total_seconds()
        if delta_seconds >= 0:
            durations.append(delta_seconds / 3600.0)
    if not durations:
        return None
    return round(sum(durations) / len(durations), 2)


def sanitize_audit_metadata(raw_json: str | None) -> dict[str, str | int | bool]:
    """Return only allowlisted short scalar metadata keys from stored audit JSON."""
    if not raw_json:
        return {}
    try:
        parsed = json.loads(raw_json)
    except (TypeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    safe: dict[str, str | int | bool] = {}
    for key, value in parsed.items():
        if key not in ALLOWED_AUDIT_METADATA:
            continue
        if isinstance(value, (str, int, bool)) and len(str(value)) <= 100:
            safe[key] = value
    return safe


def get_organization_analytics_summary(
    db: Session,
    *,
    organization_id: UUID,
    membership_id: UUID,
    days: Literal[7, 30, 90] = 30,
    now: datetime | None = None,
) -> OrganizationAnalyticsSummary:
    """Compute strictly tenant- and visibility-scoped analytics for one member."""
    current_time = _as_utc(now or datetime.now(timezone.utc))
    window_start_dt = _window_start(days, current_time)

    perm_codes = get_membership_permission_codes(
        db, organization_id=organization_id, membership_id=membership_id
    )
    visibility = request_visibility_clause(
        organization_id=organization_id,
        membership_id=membership_id,
        permission_codes=perm_codes,
        action="read",
    )

    if "requests.read.all" in perm_codes:
        scope: Literal["organization", "department", "self"] = "organization"
    elif "requests.read.department" in perm_codes:
        scope = "department"
    else:
        scope = "self"

    # 1. Request counts by status (scoped by visibility).
    status_rows = db.execute(
        select(BusinessRequest.status, func.count(BusinessRequest.id))
        .where(
            BusinessRequest.organization_id == organization_id,
            visibility,
        )
        .group_by(BusinessRequest.status)
    ).all()
    requests_by_status = {status: 0 for status in REQUEST_STATUSES}
    for req_status, count in status_rows:
        if req_status in requests_by_status:
            requests_by_status[req_status] = int(count)
    total_requests = sum(requests_by_status.values())

    # 2. Daily submission trend (scoped by visibility; UTC bucketed in Python).
    trend_timestamps = db.scalars(
        select(BusinessRequest.created_at).where(
            BusinessRequest.organization_id == organization_id,
            visibility,
            BusinessRequest.created_at >= window_start_dt,
        )
    ).all()
    daily_request_trend = _build_daily_trend(trend_timestamps, days=days, now=current_time)

    # 3. Average resolution time (closed_at - submitted_at) over visible requests.
    resolution_pairs = db.execute(
        select(BusinessRequest.submitted_at, BusinessRequest.closed_at).where(
            BusinessRequest.organization_id == organization_id,
            visibility,
            BusinessRequest.submitted_at.is_not(None),
            BusinessRequest.closed_at.is_not(None),
        )
    ).all()
    avg_resolution_hours = _average_hours((start, end) for start, end in resolution_pairs)

    # 4. Department breakdown (only for org/department readers, still visibility-scoped).
    department_breakdown: list[DepartmentRequestCount] = []
    if scope in ("organization", "department"):
        dept_rows = db.execute(
            select(
                BusinessRequest.department_id,
                Department.name,
                BusinessRequest.status,
                func.count(BusinessRequest.id),
            )
            .outerjoin(
                Department,
                and_(
                    Department.id == BusinessRequest.department_id,
                    Department.organization_id == BusinessRequest.organization_id,
                ),
            )
            .where(
                BusinessRequest.organization_id == organization_id,
                visibility,
            )
            .group_by(
                BusinessRequest.department_id,
                Department.name,
                BusinessRequest.status,
            )
        ).all()

        buckets: dict[UUID | None, dict[str, object]] = {}
        for dept_id, dept_name, req_status, count in dept_rows:
            entry = buckets.setdefault(
                dept_id,
                {
                    "department_id": dept_id,
                    "department_name": dept_name or "Unassigned",
                    "total": 0,
                    "pending": 0,
                    "approved": 0,
                    "rejected": 0,
                },
            )
            int_count = int(count)
            entry["total"] = int(entry["total"]) + int_count
            if req_status == "SUBMITTED":
                entry["pending"] = int(entry["pending"]) + int_count
            elif req_status == "APPROVED":
                entry["approved"] = int(entry["approved"]) + int_count
            elif req_status == "REJECTED":
                entry["rejected"] = int(entry["rejected"]) + int_count

        department_breakdown = [
            DepartmentRequestCount(**bucket)
            for bucket in sorted(
                buckets.values(),
                key=lambda item: (-int(item["total"]), str(item["department_name"]).lower()),
            )
        ]

    # 5. Approval summary (org-wide only for requests.read.all; candidate-only for approvers).
    approval_summary: ApprovalSummary | None = None
    can_view_all_approvals = "requests.read.all" in perm_codes
    is_approver = any(code in perm_codes for code in APPROVER_PERMISSION_CODES)

    if can_view_all_approvals or is_approver:
        task_base_filter = [ApprovalTask.organization_id == organization_id]
        task_query = select(ApprovalTask.status, func.count(ApprovalTask.id))
        turnaround_query = select(ApprovalTask.created_at, ApprovalTask.decided_at)

        if not can_view_all_approvals:
            task_query = task_query.join(
                ApprovalTaskCandidate,
                and_(
                    ApprovalTaskCandidate.organization_id == ApprovalTask.organization_id,
                    ApprovalTaskCandidate.task_id == ApprovalTask.id,
                    ApprovalTaskCandidate.membership_id == membership_id,
                ),
            )
            turnaround_query = turnaround_query.join(
                ApprovalTaskCandidate,
                and_(
                    ApprovalTaskCandidate.organization_id == ApprovalTask.organization_id,
                    ApprovalTaskCandidate.task_id == ApprovalTask.id,
                    ApprovalTaskCandidate.membership_id == membership_id,
                ),
            )

        task_status_rows = db.execute(
            task_query.where(*task_base_filter).group_by(ApprovalTask.status)
        ).all()
        task_counts = {status: 0 for status in APPROVAL_TASK_STATUSES}
        for task_status, count in task_status_rows:
            if task_status in task_counts:
                task_counts[task_status] = int(count)

        turnaround_pairs = db.execute(
            turnaround_query.where(
                *task_base_filter,
                ApprovalTask.decided_at.is_not(None),
            )
        ).all()
        avg_turnaround = _average_hours((start, end) for start, end in turnaround_pairs)
        approval_summary = ApprovalSummary(
            pending=task_counts["PENDING"],
            approved=task_counts["APPROVED"],
            rejected=task_counts["REJECTED"],
            cancelled=task_counts["CANCELLED"],
            avg_turnaround_hours=avg_turnaround,
        )

    # 6. Permission-gated organization resource counts.
    members_count = (
        int(
            db.scalar(
                select(func.count(OrganizationMembership.id)).where(
                    OrganizationMembership.organization_id == organization_id
                )
            )
            or 0
        )
        if "organization.members.manage" in perm_codes
        else None
    )
    active_departments_count = (
        int(
            db.scalar(
                select(func.count(Department.id)).where(
                    Department.organization_id == organization_id,
                    Department.is_active.is_(True),
                )
            )
            or 0
        )
        if ("organization.read" in perm_codes or "organization.departments.manage" in perm_codes)
        else None
    )
    roles_count = (
        int(
            db.scalar(
                select(func.count(Role.id)).where(Role.organization_id == organization_id)
            )
            or 0
        )
        if "organization.roles.manage" in perm_codes
        else None
    )
    workflows_count = (
        int(
            db.scalar(
                select(func.count(WorkflowDefinition.id)).where(
                    WorkflowDefinition.organization_id == organization_id
                )
            )
            or 0
        )
        if "request_types.manage" in perm_codes
        else None
    )
    templates_count = (
        int(
            db.scalar(
                select(func.count(RequestTemplate.id)).where(
                    RequestTemplate.organization_id == organization_id
                )
            )
            or 0
        )
        if "request_templates.manage" in perm_codes
        else None
    )

    return OrganizationAnalyticsSummary(
        days=days,
        scope=scope,
        total_requests=total_requests,
        requests_by_status=requests_by_status,
        daily_request_trend=daily_request_trend,
        approval_summary=approval_summary,
        department_breakdown=department_breakdown,
        org_counts=OrganizationResourceCounts(
            members=members_count,
            active_departments=active_departments_count,
            roles=roles_count,
            workflows=workflows_count,
            templates=templates_count,
        ),
        avg_resolution_hours=avg_resolution_hours,
        avg_approval_turnaround_hours=(
            approval_summary.avg_turnaround_hours if approval_summary else None
        ),
    )


def get_platform_analytics_summary(
    db: Session,
    *,
    days: Literal[7, 30, 90] = 30,
    now: datetime | None = None,
) -> PlatformAnalyticsSummary:
    """Compute platform-wide organization, application, and sanitized audit summaries."""
    current_time = _as_utc(now or datetime.now(timezone.utc))
    window_start_dt = _window_start(days, current_time)

    org_rows = db.execute(
        select(Organization.status, func.count(Organization.id)).group_by(Organization.status)
    ).all()
    organizations_by_status = {status: 0 for status in ORGANIZATION_STATUSES}
    for org_status, count in org_rows:
        if org_status in organizations_by_status:
            organizations_by_status[org_status] = int(count)
    total_organizations = sum(organizations_by_status.values())

    app_rows = db.execute(
        select(OrganizationApplication.status, func.count(OrganizationApplication.id)).group_by(
            OrganizationApplication.status
        )
    ).all()
    applications_by_status = {status: 0 for status in APPLICATION_STATUSES}
    for app_status, count in app_rows:
        if app_status in applications_by_status:
            applications_by_status[app_status] = int(count)
    total_applications = sum(applications_by_status.values())

    org_timestamps = db.scalars(
        select(Organization.created_at).where(Organization.created_at >= window_start_dt)
    ).all()
    daily_organization_trend = _build_daily_trend(org_timestamps, days=days, now=current_time)

    audit_rows = db.scalars(
        select(AuditEvent).order_by(AuditEvent.created_at.desc()).limit(20)
    ).all()
    recent_audit_events = [
        AuditEventSummary(
            id=event.id,
            organization_id=event.organization_id,
            action=event.action,
            entity_type=event.entity_type,
            entity_id=event.entity_id,
            metadata=sanitize_audit_metadata(event.metadata_json),
            created_at=event.created_at,
        )
        for event in audit_rows
    ]

    return PlatformAnalyticsSummary(
        days=days,
        total_organizations=total_organizations,
        organizations_by_status=organizations_by_status,
        total_applications=total_applications,
        applications_by_status=applications_by_status,
        daily_organization_trend=daily_organization_trend,
        recent_audit_events=recent_audit_events,
    )
