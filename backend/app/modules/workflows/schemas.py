"""Allowlisted API schemas for workflow administration and approvals."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, StringConstraints, model_validator


class WorkflowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkflowRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


WorkflowCode = Annotated[
    StrictStr,
    StringConstraints(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_-]*$"),
]
WorkflowName = Annotated[StrictStr, StringConstraints(min_length=1, max_length=150)]


class WorkflowDefinitionCreate(WorkflowInput):
    request_type_id: UUID
    code: WorkflowCode
    name: WorkflowName

    @model_validator(mode="after")
    def normalize_text(self) -> WorkflowDefinitionCreate:
        self.code = self.code.strip().casefold()
        self.name = self.name.strip()
        if not self.code or not self.name:
            raise ValueError("Workflow code and name must not be blank.")
        return self


class WorkflowDefinitionUpdate(WorkflowInput):
    name: WorkflowName | None = None
    is_active: StrictBool | None = None

    @model_validator(mode="after")
    def validate_patch(self) -> WorkflowDefinitionUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one update field is required.")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null.")
        if self.name is not None:
            self.name = self.name.strip()
            if not self.name:
                raise ValueError("Workflow name must not be blank.")
        return self


class WorkflowStepInput(WorkflowInput):
    sequence_number: Annotated[StrictInt, Field(ge=1, le=100)]
    label: Annotated[StrictStr, StringConstraints(min_length=1, max_length=150)]
    approver_permission_code: Literal[
        "approvals.approve.department", "approvals.approve.finance"
    ]
    approver_scope: Literal["ORGANIZATION", "REQUEST_DEPARTMENT"]
    department_id: UUID | None = None
    rejection_behavior: Literal["REJECT_REQUEST", "RETURN_TO_REQUESTER"] = "REJECT_REQUEST"

    @model_validator(mode="after")
    def validate_label(self) -> WorkflowStepInput:
        self.label = self.label.strip()
        if not self.label:
            raise ValueError("Step label must not be blank.")
        if self.rejection_behavior != "REJECT_REQUEST":
            raise ValueError("RETURN_TO_REQUESTER is not currently supported; use REJECT_REQUEST.")
        return self


class WorkflowStepsConfigure(WorkflowInput):
    steps: Annotated[list[WorkflowStepInput], Field(min_length=1, max_length=100)]


class WorkflowStepRead(WorkflowRead):
    id: UUID
    sequence_number: int
    label: str
    approver_permission_code: str
    approver_scope: str
    department_id: UUID | None
    rejection_behavior: str


class WorkflowVersionRead(WorkflowRead):
    id: UUID
    definition_id: UUID
    version_number: int
    status: Literal["DRAFT", "PUBLISHED"]
    published_at: datetime | None
    created_at: datetime
    updated_at: datetime
    steps: list[WorkflowStepRead] = Field(default_factory=list)


class WorkflowDefinitionRead(WorkflowRead):
    id: UUID
    request_type_id: UUID
    code: str
    name: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class WorkflowDefinitionDetailRead(WorkflowDefinitionRead):
    versions: list[WorkflowVersionRead] = Field(default_factory=list)


class ApprovalRequestRead(WorkflowRead):
    """Request data visible only to a current eligible task candidate."""

    id: UUID
    title: str
    status: str
    department_id: UUID | None
    template_version_id: UUID
    form_data: dict
    submitted_at: datetime | None


class ApprovalTaskRead(WorkflowRead):
    id: UUID
    status: Literal["PENDING", "APPROVED", "REJECTED", "CANCELLED"]
    created_at: datetime
    decided_at: datetime | None
    cancelled_at: datetime | None
    step: WorkflowStepRead
    request: ApprovalRequestRead


class ApprovalTaskPage(WorkflowInput):
    items: list[ApprovalTaskRead]
    total: int
    page: int
    page_size: int


class WorkflowHistoryActorRead(WorkflowRead):
    """Minimal actor identity suitable for request history."""

    display_name: str


class WorkflowHistoryEventRead(WorkflowRead):
    """Allowlisted workflow/request history event; excludes payloads and internals."""

    event_type: Literal[
        "RUN_CREATED",
        "TASK_CREATED",
        "APPROVED",
        "REJECTED",
        "CANCELLED",
        "COMPLETED",
        "SUBMITTED",
        "WITHDRAWN",
    ]
    occurred_at: datetime
    actor: WorkflowHistoryActorRead | None = None
    task_id: UUID | None = None
    step_sequence_number: int | None = None
    step_label: str | None = None
    previous_status: str | None = None
    new_status: str | None = None
    metadata: dict[str, int] = Field(default_factory=dict)
