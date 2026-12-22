"""Identity persistence and authentication use cases."""

import secrets

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.identity.models import User
from app.modules.identity.security import hash_password, verify_password

# A random throwaway hash makes unknown-account login attempts perform an Argon2
# verification too, reducing the timing difference between unknown and known emails.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))


class DuplicateEmailError(ValueError):
    """Raised when an email already belongs to a global user identity."""


def normalize_email(email: str) -> str:
    """Normalize email consistently for reads and writes."""
    return email.strip().casefold()


def register_user(db: Session, *, name: str, email: str, password: str) -> User:
    normalized_email = normalize_email(email)
    existing = db.scalar(select(User.id).where(User.email == normalized_email))
    if existing is not None:
        raise DuplicateEmailError

    user = User(
        display_name=name.strip(),
        email=normalized_email,
        password_hash=hash_password(password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # Resolve a concurrent duplicate registration without returning raw driver
        # errors, which can include submitted values.
        if db.scalar(select(User.id).where(User.email == normalized_email)) is not None:
            raise DuplicateEmailError from exc
        raise
    db.refresh(user)
    return user


def authenticate_user(db: Session, *, email: str, password: str) -> User | None:
    normalized_email = normalize_email(email)
    user = db.scalar(select(User).where(User.email == normalized_email))
    candidate_hash = user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
    password_matches = verify_password(password, candidate_hash)
    if user is None or not password_matches or not user.is_active:
        return None
    return user


def to_user_response(user: User) -> dict[str, object]:
    """Build an allowlisted response independent of ORM model serialization."""
    return {"id": user.id, "name": user.display_name, "email": user.email}


def verify_own_email(db: Session, *, user: User) -> User:
    """Mark only the authenticated user's email as verified for local dev testing."""
    if not user.email_verified:
        user.email_verified = True
        db.add(user)
        db.commit()
        db.refresh(user)
    return user
