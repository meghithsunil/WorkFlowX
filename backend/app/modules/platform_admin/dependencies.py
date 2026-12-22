"""Platform-admin authorization independent of organization roles."""

from typing import Annotated

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.modules.identity.dependencies import CurrentUser
from app.modules.platform_admin.models import PlatformAdministrator


def get_current_platform_administrator(
    user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
) -> PlatformAdministrator:
    administrator = db.scalar(
        select(PlatformAdministrator).where(
            PlatformAdministrator.user_id == user.id,
            PlatformAdministrator.is_active.is_(True),
        )
    )
    if administrator is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform administrator access is required.",
        )
    return administrator


CurrentPlatformAdministrator = Annotated[
    PlatformAdministrator, Depends(get_current_platform_administrator)
]
