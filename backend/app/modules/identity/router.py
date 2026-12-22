"""Authentication and current-user API endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.rate_limit import limiter
from app.database.connection import get_db
from app.modules.identity.dependencies import CurrentUser
from app.modules.identity.schemas import (
    AccessTokenResponse,
    DevVerifyEmailRequest,
    DevVerifyEmailResponse,
    LoginRequest,
    RegisterRequest,
    UserResponse,
)
from app.modules.identity.security import create_access_token
from app.modules.identity.service import (
    DuplicateEmailError,
    authenticate_user,
    register_user,
    to_user_response,
    verify_own_email,
)

router = APIRouter(prefix="/auth", tags=["authentication"])
DatabaseSession = Annotated[Session, Depends(get_db)]


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a user account",
)
@limiter.limit(settings.auth_register_rate_limit)
def register(
    request: Request,
    response: Response,
    payload: RegisterRequest,
    db: DatabaseSession,
) -> dict[str, object]:
    try:
        user = register_user(
            db,
            name=payload.name,
            email=str(payload.email),
            password=payload.password.get_secret_value(),
        )
    except DuplicateEmailError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from None
    return to_user_response(user)


@router.post(
    "/login",
    response_model=AccessTokenResponse,
    summary="Create an access token",
)
@limiter.limit(settings.auth_login_rate_limit)
def login(
    request: Request,
    response: Response,
    payload: LoginRequest,
    db: DatabaseSession,
) -> AccessTokenResponse:
    user = authenticate_user(
        db,
        email=str(payload.email),
        password=payload.password.get_secret_value(),
    )
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return AccessTokenResponse(
        access_token=create_access_token(user.id),
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Get the authenticated user",
)
def current_user(user: CurrentUser) -> dict[str, object]:
    return to_user_response(user)


@router.post(
    "/dev/verify-email",
    response_model=DevVerifyEmailResponse,
    summary="Development-only self email verification",
)
def dev_verify_email(
    user: CurrentUser,
    db: DatabaseSession,
    _payload: DevVerifyEmailRequest | None = None,
) -> DevVerifyEmailResponse:
    if not settings.can_dev_self_verify_email:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found.",
        )
    verified = verify_own_email(db, user=user)
    return DevVerifyEmailResponse(
        id=verified.id,
        email=verified.email,
        email_verified=verified.email_verified,
    )
