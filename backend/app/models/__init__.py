"""Import all model modules so shared metadata is complete for Alembic."""

from app.modules.access.models import MembershipRole, Permission, Role
from app.modules.identity.models import User
from app.modules.notifications.models import Notification
from app.modules.organizations.models import (
    Department,
    DepartmentMembership,
    Organization,
    OrganizationApplication,
    OrganizationMembership,
    OrganizationInvitation,
    AuditEvent,
)
from app.modules.platform_admin.models import PlatformAdministrator
from app.modules.requests.models import (
    BusinessRequest,
    RequestAttachment,
    RequestComment,
    RequestStatusHistory,
    RequestTemplate,
    RequestTemplateVersion,
    RequestType,
)
from app.modules.workflows.models import (
    ApprovalDecision,
    ApprovalTask,
    ApprovalTaskCandidate,
    WorkflowDefinition,
    WorkflowHistory,
    WorkflowRun,
    WorkflowStep,
    WorkflowVersion,
)

__all__ = [
    "Department",
    "DepartmentMembership",
    "MembershipRole",
    "Notification",
    "Organization",
    "OrganizationApplication",
    "OrganizationMembership",
    "OrganizationInvitation",
    "AuditEvent",
    "BusinessRequest",
    "PlatformAdministrator",
    "Permission",
    "Role",
    "RequestAttachment",
    "RequestComment",
    "RequestStatusHistory",
    "RequestTemplate",
    "RequestTemplateVersion",
    "RequestType",
    "User",
    "ApprovalDecision",
    "ApprovalTask",
    "ApprovalTaskCandidate",
    "WorkflowDefinition",
    "WorkflowHistory",
    "WorkflowRun",
    "WorkflowStep",
    "WorkflowVersion",
]
