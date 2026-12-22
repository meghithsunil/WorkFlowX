"""Validated authentication request and safe response schemas."""

from typing import Annotated
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    field_validator,
)


def _normalize_email(value: object) -> object:
    if isinstance(value, str):
        return value.strip().casefold()
    return value


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=200)]
    email: EmailStr
    password: SecretStr

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name must not be blank.")
        return value

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        return _normalize_email(value)

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: SecretStr) -> SecretStr:
        password = value.get_secret_value()
        if len(password) < 12:
            raise ValueError("Password must be at least 12 characters long.")
        if len(password) > 128:
            raise ValueError("Password must not exceed 128 characters.")
        if not password.strip():
            raise ValueError("Password must not be blank.")
        return value


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: SecretStr

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        return _normalize_email(value)


class UserResponse(BaseModel):
    """Allowlisted user fields; intentionally excludes password_hash."""

    id: UUID
    name: str
    email: str


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class DevVerifyEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DevVerifyEmailResponse(BaseModel):
    id: UUID
    email: str
    email_verified: bool
