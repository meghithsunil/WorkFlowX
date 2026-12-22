"""FastAPI routes for organization and platform analytics summaries."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.analytics.schemas import (
    OrganizationAnalyticsSummary,
    PlatformAnalyticsSummary,
)
from app.modules.analytics.service import (
    get_organization_analytics_summary,
    get_platform_analytics_summary,
)
from app.modules.organizations.context import require_active_context
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.platform_admin.dependencies import CurrentPlatformAdministrator

ALLOWED_WINDOWS = (7, 30, 90)
DatabaseSession = Annotated[Session, Depends(get_db)]
ActiveContext = Annotated[
    tuple[Organization, OrganizationMembership], Depends(require_active_context)
]

org_router = APIRouter(prefix="/organization/analytics", tags=["analytics"])
platform_router = APIRouter(prefix="/platform/analytics", tags=["platform analytics"])


def _validate_days(days: int) -> Literal[7, 30, 90]:
    if days not in ALLOWED_WINDOWS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="days must be one of 7, 30, or 90.",
        )
    return days  # type: ignore[return-value]


@org_router.get(
    "/summary",
    response_model=OrganizationAnalyticsSummary,
    summary="Get tenant- and visibility-scoped organization analytics summary",
)
def organization_analytics_summary(
    db: DatabaseSession,
    context: ActiveContext,
    days: int = Query(default=30),
) -> OrganizationAnalyticsSummary:
    validated_days = _validate_days(days)
    organization, membership = context
    return get_organization_analytics_summary(
        db,
        organization_id=organization.id,
        membership_id=membership.id,
        days=validated_days,
    )


@platform_router.get(
    "/summary",
    response_model=PlatformAnalyticsSummary,
    summary="Get platform-wide analytics summary for platform administrators",
)
def platform_analytics_summary(
    _admin: CurrentPlatformAdministrator,
    db: DatabaseSession,
    days: int = Query(default=30),
) -> PlatformAnalyticsSummary:
    validated_days = _validate_days(days)
    return get_platform_analytics_summary(db, days=validated_days)
