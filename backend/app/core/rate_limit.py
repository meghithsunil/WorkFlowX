"""Shared rate limiter configuration for public authentication endpoints."""

from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import Settings, settings


def build_limiter(config: Settings = settings) -> Limiter:
    """Build a limiter, requiring shared storage outside local/test environments."""
    storage_uri = config.rate_limit_storage_uri
    if storage_uri is None and not config.uses_local_rate_limit_storage:
        raise RuntimeError(
            "RATE_LIMIT_STORAGE_URI must be configured outside local development."
        )

    storage_options = {"wrap_exceptions": True} if storage_uri is not None else {}
    return Limiter(
        key_func=get_remote_address,
        storage_uri=(storage_uri.get_secret_value() if storage_uri else None),
        storage_options=storage_options,
        headers_enabled=True,
        swallow_errors=False,
        key_style="endpoint",
    )


limiter = build_limiter()
