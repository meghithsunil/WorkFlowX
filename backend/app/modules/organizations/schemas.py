"""Organization onboarding and safe read schemas."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
)

CompanyName = Annotated[str, Field(min_length=1, max_length=200)]
CompanyEmail = Annotated[EmailStr, Field(max_length=320)]
CompanyPhone = Annotated[str | None, Field(default=None, max_length=40)]
CompanyWebsite = Annotated[AnyHttpUrl | None, Field(default=None)]


class OrganizationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: CompanyName
    company_email: CompanyEmail
    company_phone: CompanyPhone = None
    website: CompanyWebsite = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Company name must not be blank.")
        return normalized

    @field_validator("company_email", mode="before")
    @classmethod
    def normalize_company_email(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().casefold()
        return value


class OrganizationResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    company_email: str | None
    company_phone: str | None
    website: str | None
    registration_mode: str | None
    status: str
    is_active: bool


class MembershipResponse(BaseModel):
    id: UUID
    organization_id: UUID
    status: str
    roles: list[str]
    permissions: list[str] = Field(default_factory=list)


class OrganizationApplicationCreateRequest(OrganizationCreateRequest):
    pass


class OrganizationApplicationResponse(BaseModel):
    id: UUID
    company_name: str
    company_email: str
    company_phone: str | None
    website: str | None
    applicant_name: str
    applicant_email: str
    status: str
    submitted_at: datetime
    reviewed_at: datetime | None
    rejection_reason: str | None
    organization_id: UUID | None


class ApplicationRejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, Field(min_length=1, max_length=1000)]

    def normalized_reason(self) -> str:
        value = self.reason.strip()
        if not value:
            raise ValueError("Rejection reason must not be blank.")
        return value
