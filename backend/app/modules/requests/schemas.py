"""Pydantic schemas for Phase 5 request management inputs and outputs.

These schemas validate payload shape only. Tenant ownership and permission
checks belong in request services and API dependencies.
"""

from __future__ import annotations

from datetime import datetime
from math import isfinite
import re
from typing import Annotated, Any, Literal, Union
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    StringConstraints,
    field_validator,
    model_validator,
)


class InputSchema(BaseModel):
    """Base for client input models: reject undeclared/server-owned fields."""

    model_config = ConfigDict(extra="forbid")


class ReadSchema(BaseModel):
    """Base for allowlisted ORM response schemas."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")


RequestStatus = Literal[
    "DRAFT", "SUBMITTED", "WITHDRAWN", "CANCELLED", "APPROVED", "REJECTED"
]
TemplateVersionStatus = Literal["DRAFT", "PUBLISHED"]
AttachmentScanStatus = Literal["QUARANTINED", "CLEAN", "REJECTED", "SCAN_FAILED"]

_Code = Annotated[
    StrictStr,
    StringConstraints(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_-]*$"),
]
_Slug = Annotated[
    StrictStr,
    StringConstraints(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9_-]*$"),
]
_FieldId = Annotated[
    StrictStr,
    StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$"),
]
_Label = Annotated[StrictStr, StringConstraints(min_length=1, max_length=200)]


def _clean_required_text(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("Value must not be blank.")
    return normalized


class RequestTypeCreate(InputSchema):
    code: _Code
    name: Annotated[StrictStr, StringConstraints(min_length=1, max_length=150)]
    description: Annotated[StrictStr, StringConstraints(max_length=1000)] | None = None
    approval_required: StrictBool = False

    @field_validator("code", mode="before")
    @classmethod
    def normalize_code(cls, value: object) -> object:
        return value.strip().casefold() if isinstance(value, str) else value

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return _clean_required_text(value)


class RequestTypeUpdate(InputSchema):
    code: _Code | None = None
    name: Annotated[StrictStr, StringConstraints(min_length=1, max_length=150)] | None = None
    description: Annotated[StrictStr, StringConstraints(max_length=1000)] | None = None
    is_active: StrictBool | None = None
    approval_required: StrictBool | None = None

    @field_validator("code", mode="before")
    @classmethod
    def normalize_code(cls, value: object) -> object:
        return value.strip().casefold() if isinstance(value, str) else value

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        return _clean_required_text(value) if value is not None else None

    @model_validator(mode="after")
    def validate_patch(self) -> RequestTypeUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one update field is required.")
        for field_name in ("code", "name", "is_active", "approval_required"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self


class RequestTypeRead(ReadSchema):
    id: UUID
    organization_id: UUID
    code: str
    name: str
    description: str | None
    is_active: bool
    approval_required: bool
    created_at: datetime
    updated_at: datetime


class RequestTemplateCreate(InputSchema):
    request_type_id: UUID
    slug: _Slug
    name: Annotated[StrictStr, StringConstraints(min_length=1, max_length=200)]
    description: Annotated[StrictStr, StringConstraints(max_length=2000)] | None = None

    @field_validator("slug", mode="before")
    @classmethod
    def normalize_slug(cls, value: object) -> object:
        return value.strip().casefold() if isinstance(value, str) else value

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return _clean_required_text(value)


class RequestTemplateUpdate(InputSchema):
    request_type_id: UUID | None = None
    slug: _Slug | None = None
    name: Annotated[StrictStr, StringConstraints(min_length=1, max_length=200)] | None = None
    description: Annotated[StrictStr, StringConstraints(max_length=2000)] | None = None
    is_active: StrictBool | None = None

    @field_validator("slug", mode="before")
    @classmethod
    def normalize_slug(cls, value: object) -> object:
        return value.strip().casefold() if isinstance(value, str) else value

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        return _clean_required_text(value) if value is not None else None

    @model_validator(mode="after")
    def validate_patch(self) -> RequestTemplateUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one update field is required.")
        for field_name in ("request_type_id", "slug", "name", "is_active"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self


class RequestTemplateRead(ReadSchema):
    id: UUID
    organization_id: UUID
    request_type_id: UUID
    slug: str
    name: str
    description: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class AvailableRequestTypeRead(ReadSchema):
    """Minimal request-type representation for employee form discovery."""

    id: UUID
    code: str
    name: str
    description: str | None


class AvailableRequestTemplateRead(ReadSchema):
    """Minimal active template representation for employee form discovery."""

    id: UUID
    request_type_id: UUID
    slug: str
    name: str
    description: str | None


class FormOption(InputSchema):
    value: Annotated[StrictStr, StringConstraints(min_length=1, max_length=128)]
    label: _Label

    @field_validator("value", "label")
    @classmethod
    def trim_text(cls, value: str) -> str:
        return _clean_required_text(value)


class FormFieldBase(InputSchema):
    id: _FieldId
    label: _Label
    required: StrictBool = False

    @field_validator("label")
    @classmethod
    def normalize_label(cls, value: str) -> str:
        return _clean_required_text(value)


class TextField(FormFieldBase):
    type: Literal["text"]
    min_length: Annotated[StrictInt, Field(ge=0, le=10000)] | None = None
    max_length: Annotated[StrictInt, Field(ge=1, le=10000)] | None = None

    @model_validator(mode="after")
    def validate_length_bounds(self) -> TextField:
        if self.min_length is not None and self.max_length is not None:
            if self.min_length > self.max_length:
                raise ValueError("min_length must not exceed max_length.")
        return self


class TextAreaField(FormFieldBase):
    type: Literal["textarea"]
    min_length: Annotated[StrictInt, Field(ge=0, le=100000)] | None = None
    max_length: Annotated[StrictInt, Field(ge=1, le=100000)] | None = None

    @model_validator(mode="after")
    def validate_length_bounds(self) -> TextAreaField:
        if self.min_length is not None and self.max_length is not None:
            if self.min_length > self.max_length:
                raise ValueError("min_length must not exceed max_length.")
        return self


NumberBound = StrictInt | StrictFloat


class NumberField(FormFieldBase):
    type: Literal["number"]
    minimum: NumberBound | None = None
    maximum: NumberBound | None = None

    @model_validator(mode="after")
    def validate_number_bounds(self) -> NumberField:
        for bound in (self.minimum, self.maximum):
            if isinstance(bound, float) and not isfinite(bound):
                raise ValueError("Numeric bounds must be finite.")
        if self.minimum is not None and self.maximum is not None:
            if self.minimum > self.maximum:
                raise ValueError("minimum must not exceed maximum.")
        return self


class DateField(FormFieldBase):
    type: Literal["date"]


class SelectField(FormFieldBase):
    type: Literal["select"]
    options: Annotated[list[FormOption], Field(min_length=1, max_length=100)]
    multiple: StrictBool = False
    min_selections: Annotated[StrictInt, Field(ge=0, le=100)] | None = None
    max_selections: Annotated[StrictInt, Field(ge=1, le=100)] | None = None

    @model_validator(mode="after")
    def validate_options_and_selections(self) -> SelectField:
        option_values = [option.value for option in self.options]
        if len(option_values) != len(set(option_values)):
            raise ValueError("Select option values must be unique.")
        if not self.multiple and (
            self.min_selections is not None or self.max_selections is not None
        ):
            raise ValueError("Selection-count bounds require multiple=true.")
        if self.min_selections is not None and self.max_selections is not None:
            if self.min_selections > self.max_selections:
                raise ValueError("min_selections must not exceed max_selections.")
        return self


class CheckboxField(FormFieldBase):
    type: Literal["checkbox"]


class FileField(FormFieldBase):
    """File reference definition; this does not implement upload or download."""

    type: Literal["file"]
    multiple: StrictBool = False
    max_items: Annotated[StrictInt, Field(ge=1, le=20)] | None = None
    allowed_mime_types: Annotated[
        list[Annotated[StrictStr, StringConstraints(min_length=3, max_length=100)]],
        Field(max_length=30),
    ] | None = None

    @field_validator("allowed_mime_types")
    @classmethod
    def validate_mime_types(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        if len(values) != len(set(values)):
            raise ValueError("allowed_mime_types must not contain duplicates.")
        mime_pattern = re.compile(r"^[A-Za-z0-9.+-]+/(?:[A-Za-z0-9.+*-]+)$")
        if any(not mime_pattern.fullmatch(value) for value in values):
            raise ValueError("allowed_mime_types contains an invalid media type.")
        return values

    @model_validator(mode="after")
    def validate_file_bounds(self) -> FileField:
        if not self.multiple and self.max_items not in (None, 1):
            raise ValueError("max_items greater than one requires multiple=true.")
        return self


FormFieldDefinition = Annotated[
    Union[
        TextField,
        TextAreaField,
        NumberField,
        DateField,
        SelectField,
        CheckboxField,
        FileField,
    ],
    Field(discriminator="type"),
]


class FormDefinition(InputSchema):
    """Version-1 dynamic form shape stored in a template-version JSON column."""

    fields: Annotated[list[FormFieldDefinition], Field(max_length=200)] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def validate_unique_field_ids(self) -> FormDefinition:
        field_ids = [form_field.id for form_field in self.fields]
        if len(field_ids) != len(set(field_ids)):
            raise ValueError("Form field identifiers must be unique.")
        return self


class TemplateVersionDraftCreate(InputSchema):
    form_definition: FormDefinition
    ui_schema: dict[str, Any] | None = None


class TemplateVersionDraftUpdate(InputSchema):
    form_definition: FormDefinition | None = None
    ui_schema: dict[str, Any] | None = None

    @model_validator(mode="after")
    def validate_patch(self) -> TemplateVersionDraftUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one update field is required.")
        if "form_definition" in self.model_fields_set and self.form_definition is None:
            raise ValueError("form_definition cannot be null.")
        return self


class TemplateVersionPublishRequest(InputSchema):
    """Empty request body; publication status and timestamp are server-owned."""


class TemplateVersionRead(ReadSchema):
    id: UUID
    organization_id: UUID
    template_id: UUID
    version_number: int
    definition_version: int
    form_definition: FormDefinition
    ui_schema: dict[str, Any] | None
    status: TemplateVersionStatus
    created_by_membership_id: UUID
    published_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PublishedTemplateVersionRead(ReadSchema):
    """Published form definition exposed to authenticated organization members."""

    id: UUID
    template_id: UUID
    version_number: int
    definition_version: int
    form_definition: FormDefinition
    ui_schema: dict[str, Any] | None
    published_at: datetime


class BusinessRequestCreate(InputSchema):
    template_version_id: UUID
    title: Annotated[StrictStr, StringConstraints(min_length=1, max_length=200)]
    form_data: dict[str, Any] = Field(default_factory=dict)
    # This is only a requested selection. The lifecycle verifies that it is an
    # active department assignment of the authenticated organization member.
    department_id: UUID | None = None
    idempotency_key: Annotated[StrictStr, StringConstraints(min_length=16, max_length=128)] | None = None

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        return _clean_required_text(value)


class BusinessRequestUpdate(InputSchema):
    title: Annotated[StrictStr, StringConstraints(min_length=1, max_length=200)] | None = None
    form_data: dict[str, Any] | None = None
    department_id: UUID | None = None

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str | None) -> str | None:
        return _clean_required_text(value) if value is not None else None

    @model_validator(mode="after")
    def validate_patch(self) -> BusinessRequestUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one update field is required.")
        if "title" in self.model_fields_set and self.title is None:
            raise ValueError("title cannot be null.")
        if "form_data" in self.model_fields_set and self.form_data is None:
            raise ValueError("form_data cannot be null.")
        return self


class BusinessRequestRead(ReadSchema):
    id: UUID
    organization_id: UUID
    requester_membership_id: UUID
    department_id: UUID | None
    template_id: UUID
    template_version_id: UUID
    title: str
    form_data: dict[str, Any]
    status: RequestStatus
    submitted_at: datetime | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BusinessRequestSummary(ReadSchema):
    """List representation intentionally omitting dynamic form answers."""

    id: UUID
    organization_id: UUID
    requester_membership_id: UUID
    template_id: UUID
    template_version_id: UUID
    title: str
    status: RequestStatus
    submitted_at: datetime | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BusinessRequestPage(InputSchema):
    items: list[BusinessRequestSummary]
    total: int
    page: int
    page_size: int


class RequestCommentCreate(InputSchema):
    body: Annotated[StrictStr, StringConstraints(min_length=1, max_length=10000)]

    @field_validator("body")
    @classmethod
    def normalize_body(cls, value: str) -> str:
        return _clean_required_text(value)


class RequestCommentRead(ReadSchema):
    id: UUID
    organization_id: UUID
    request_id: UUID
    author_membership_id: UUID
    body: str
    created_at: datetime
    deleted_at: datetime | None


class RequestCommentPage(InputSchema):
    items: list[RequestCommentRead]
    total: int
    page: int
    page_size: int


class RequestStatusHistoryRead(ReadSchema):
    id: UUID
    organization_id: UUID
    request_id: UUID
    sequence_number: int
    from_status: RequestStatus | None
    to_status: RequestStatus
    actor_membership_id: UUID | None
    reason: str | None
    created_at: datetime


class RequestAttachmentRead(ReadSchema):
    """Safe metadata; private storage keys and content hashes are omitted."""

    id: UUID
    organization_id: UUID
    request_id: UUID
    uploaded_by_membership_id: UUID
    original_filename: str
    media_type: str
    size_bytes: int
    scan_status: AttachmentScanStatus
    created_at: datetime
    deleted_at: datetime | None
