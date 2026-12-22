"""Password hashing and JWT access-token primitives."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import (
    InvalidHashError,
    VerificationError,
    VerifyMismatchError,
)
from jwt import InvalidTokenError

from app.core.config import settings

_password_hasher = PasswordHasher()


class TokenConfigurationError(RuntimeError):
    """Raised when the API has no safe JWT signing configuration."""


class InvalidAccessToken(ValueError):
    """Raised when an access token is missing valid claims or a valid signature."""


def hash_password(password: str) -> str:
    """Hash a plaintext password with Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a password without leaking malformed-hash errors to callers."""
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def _signing_key() -> str:
    key = settings.jwt_secret_key.get_secret_value()
    if len(key.encode("utf-8")) < 32:
        raise TokenConfigurationError(
            "JWT_SECRET_KEY must contain at least 32 bytes; configure it in backend/.env."
        )
    return key


def create_access_token(user_id: UUID, *, now: datetime | None = None) -> str:
    """Create a signed, short-lived JWT with only the global user subject."""
    issued_at = now or datetime.now(UTC)
    if issued_at.tzinfo is None:
        issued_at = issued_at.replace(tzinfo=UTC)
    expires_at = issued_at + timedelta(minutes=settings.access_token_expire_minutes)
    claims = {
        "sub": str(user_id),
        "iat": issued_at,
        "exp": expires_at,
        "iss": settings.jwt_issuer,
    }
    return jwt.encode(
        claims,
        _signing_key(),
        algorithm=settings.jwt_algorithm,
    )


def decode_access_token(token: str) -> UUID:
    """Verify JWT signature, issuer, expiry, required claims, and UUID subject."""
    try:
        claims = jwt.decode(
            token,
            _signing_key(),
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "iat", "exp", "iss"]},
        )
        return UUID(claims["sub"])
    except (InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise InvalidAccessToken from exc
