"""Versioned API router."""

from fastapi import APIRouter

from app.modules.analytics.router import (
    org_router as org_analytics_router,
    platform_router as platform_analytics_router,
)
from app.modules.identity.router import router as identity_router
from app.modules.organization_applications.router import router as application_router
from app.modules.notifications.router import router as notifications_router
from app.modules.organizations.router import router as organization_router
from app.modules.platform_admin.router import (
    organizations_router as platform_organizations_router,
    router as platform_admin_router,
)
from app.modules.organizations.administration_router import router as organization_admin_router
from app.modules.requests.router import router as request_management_router
from app.modules.requests.lifecycle_router import router as request_lifecycle_router
from app.modules.requests.comments_router import router as request_comments_router
from app.modules.requests.attachments_router import router as request_attachments_router
from app.modules.requests.catalog_router import router as request_catalog_router
from app.modules.workflows.router import router as workflow_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(identity_router)
api_v1_router.include_router(organization_router)
api_v1_router.include_router(application_router)
api_v1_router.include_router(platform_admin_router)
api_v1_router.include_router(platform_organizations_router)
api_v1_router.include_router(organization_admin_router)
api_v1_router.include_router(request_management_router)
api_v1_router.include_router(request_lifecycle_router)
api_v1_router.include_router(request_comments_router)
api_v1_router.include_router(request_attachments_router)
api_v1_router.include_router(request_catalog_router)
api_v1_router.include_router(workflow_router)
api_v1_router.include_router(notifications_router)
api_v1_router.include_router(org_analytics_router)
api_v1_router.include_router(platform_analytics_router)
