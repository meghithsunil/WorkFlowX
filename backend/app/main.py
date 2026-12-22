"""FastAPI application entry point."""

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from limits.errors import StorageError
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.router import api_v1_router
from app.core.config import settings
from app.core.rate_limit import limiter
from app.database.connection import engine
from app.modules.requests.upload_limits import (
    AttachmentRequestTooLarge,
    AttachmentUploadBodyLimitMiddleware,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("workflowx")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Release pooled database connections when the application shuts down."""
    try:
        yield
    finally:
        engine.dispose()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    debug=settings.debug_enabled,
    docs_url="/docs" if settings.debug_enabled else None,
    redoc_url="/redoc" if settings.debug_enabled else None,
    openapi_url="/openapi.json" if settings.debug_enabled else None,
    lifespan=lifespan,
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(AttachmentUploadBodyLimitMiddleware)


@app.exception_handler(AttachmentRequestTooLarge)
async def handle_oversized_attachment(
    request: Request, exc: AttachmentRequestTooLarge
) -> JSONResponse:
    return JSONResponse(
        status_code=413,
        content={"detail": "Attachment exceeds the configured size limit."},
    )


@app.exception_handler(StorageError)
async def handle_rate_limit_storage_error(
    request: Request, exc: StorageError
) -> JSONResponse:
    """Fail closed with a generic response when shared counters are unavailable."""
    logger.error(
        "Rate limit storage unavailable for %s %s",
        request.method,
        request.url.path,
    )
    return JSONResponse(
        status_code=503,
        content={"detail": "Authentication is temporarily unavailable."},
        headers={"Retry-After": "1"},
    )


@app.get("/", tags=["system"], summary="API welcome")
def root() -> dict[str, str]:
    """Return a small response confirming the API application is running."""
    return {"message": "Welcome to WorkFlowX API"}


@app.get("/health", tags=["system"], summary="Health check")
def health_check() -> JSONResponse:
    """Check application and MySQL connectivity without returning connection data."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        # Never log the exception text or connection URL: driver errors may contain
        # connection details. The exception type is enough for an initial diagnosis.
        logger.warning("Database connectivity check failed (%s)", type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "database": "unavailable"},
        )
    return JSONResponse(
        status_code=200,
        content={"status": "ok", "database": "connected"},
    )


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Log sanitized failure context and return a generic server error response."""
    logger.error(
        "Unhandled error while processing %s %s (exception type: %s)",
        request.method,
        request.url.path,
        type(exc).__name__,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "An unexpected server error occurred."},
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Return validation locations without echoing submitted values like passwords."""
    safe_errors = [
        {
            "loc": error.get("loc", ()),
            "msg": error.get("msg", "Invalid value."),
            "type": error.get("type", "value_error"),
        }
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": safe_errors})


app.include_router(api_v1_router)
