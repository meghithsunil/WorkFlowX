"""Central tenant-scoped visibility policy for requests and related resources.

Future comment and attachment services should use this module's action scopes
instead of implementing their own ownership or department checks.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from sqlalchemy import and_, exists, or_, select, true
from sqlalchemy.orm import Session

from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.organizations.models import (
    Department,
    DepartmentMembership,
    OrganizationMembership,
)
from app.modules.requests.models import BusinessRequest

RequestAccessAction = Literal["read", "comment", "attachment_read"]

ACTION_PERMISSIONS: dict[RequestAccessAction, tuple[str, str]] = {
    "read": ("requests.read.department", "requests.read.all"),
    "comment": ("requests.comment.department", "requests.comment.all"),
    "attachment_read": (
        "requests.attachments.read.department",
        "requests.attachments.read.all",
    ),
}


class RequestVisibilityError(Exception):
    """Permission failure raised by request visibility or action checks."""

    def __init__(self, message: str = "Request permission is required.", *, status_code: int = 403):
        super().__init__(message)
        self.status_code = status_code


def get_membership_permission_codes(
    db: Session, *, organization_id: UUID, membership_id: UUID
) -> frozenset[str]:
    """Return only permissions granted through active roles in this tenant."""
    codes = db.scalars(
        select(Permission.code)
        .join(Role.permissions)
        .join(
            MembershipRole,
            and_(
                MembershipRole.role_id == Role.id,
                MembershipRole.organization_id == Role.organization_id,
            ),
        )
        .where(
            MembershipRole.organization_id == organization_id,
            MembershipRole.membership_id == membership_id,
            Role.organization_id == organization_id,
            Role.is_active.is_(True),
        )
    ).all()
    return frozenset(codes)


def request_visibility_clause(
    *,
    organization_id: UUID,
    membership_id: UUID,
    permission_codes: frozenset[str],
    action: RequestAccessAction = "read",
):
    """Build the shared owner / department / organization visibility predicate.

    Callers must also constrain the outer request query by ``organization_id``.
    Department access requires an active organization membership, an existing
    department assignment, and an active department, in addition to the matching
    department permission.
    """
    department_permission, organization_permission = ACTION_PERMISSIONS[action]
    predicates = [
        BusinessRequest.requester_membership_id == membership_id,
    ]
    if organization_permission in permission_codes:
        predicates.append(true())
    if department_permission in permission_codes:
        active_assignment = exists(
            select(1)
            .select_from(DepartmentMembership)
            .join(
                Department,
                and_(
                    Department.id == DepartmentMembership.department_id,
                    Department.organization_id == DepartmentMembership.organization_id,
                ),
            )
            .join(
                OrganizationMembership,
                and_(
                    OrganizationMembership.id == DepartmentMembership.membership_id,
                    OrganizationMembership.organization_id
                    == DepartmentMembership.organization_id,
                ),
            )
            .where(
                DepartmentMembership.organization_id == organization_id,
                DepartmentMembership.membership_id == membership_id,
                DepartmentMembership.department_id == BusinessRequest.department_id,
                Department.is_active.is_(True),
                OrganizationMembership.status == "active",
            )
        )
        predicates.append(active_assignment)
    return or_(*predicates)


def visible_request_statement(
    db: Session,
    *,
    organization_id: UUID,
    membership_id: UUID,
    action: RequestAccessAction = "read",
):
    """Base tenant-scoped SELECT for accessible requests; reusable by services."""
    permissions = get_membership_permission_codes(
        db, organization_id=organization_id, membership_id=membership_id
    )
    return select(BusinessRequest).where(
        BusinessRequest.organization_id == organization_id,
        request_visibility_clause(
            organization_id=organization_id,
            membership_id=membership_id,
            permission_codes=permissions,
            action=action,
        ),
    )


def get_visible_request(
    db: Session,
    *,
    organization_id: UUID,
    membership_id: UUID,
    request_id: UUID,
    action: RequestAccessAction = "read",
    lock: bool = False,
) -> BusinessRequest | None:
    """Return a tenant-visible request or ``None`` without revealing existence."""
    statement = visible_request_statement(
        db,
        organization_id=organization_id,
        membership_id=membership_id,
        action=action,
    ).where(BusinessRequest.id == request_id)
    if lock:
        statement = statement.with_for_update()
    return db.scalar(statement)


def get_commentable_request(
    db: Session,
    *,
    organization_id: UUID,
    membership_id: UUID,
    request_id: UUID,
    lock: bool = False,
) -> BusinessRequest | None:
    """Require request read visibility and the matching comment capability.

    Owners can comment on their own requests. Other members need both the
    applicable request read scope and its matching comment scope, plus the
    active department assignment for department-scoped access.
    """
    request = get_visible_request(
        db,
        organization_id=organization_id,
        membership_id=membership_id,
        request_id=request_id,
        action="read",
        lock=lock,
    )
    if request is None:
        return None

    permissions = get_membership_permission_codes(
        db, organization_id=organization_id, membership_id=membership_id
    )
    can_comment = db.scalar(
        select(BusinessRequest.id).where(
            BusinessRequest.organization_id == organization_id,
            BusinessRequest.id == request_id,
            request_visibility_clause(
                organization_id=organization_id,
                membership_id=membership_id,
                permission_codes=permissions,
                action="comment",
            ),
        )
    )
    if can_comment is None:
        raise RequestVisibilityError("Comment permission is required.", status_code=403)
    return request


def require_explicit_permission(
    db: Session,
    *,
    organization_id: UUID,
    membership_id: UUID,
    permission_code: str,
) -> None:
    """Enforce a separate action permission, e.g. cancellation."""
    if permission_code not in get_membership_permission_codes(
        db, organization_id=organization_id, membership_id=membership_id
    ):
        raise RequestVisibilityError()
