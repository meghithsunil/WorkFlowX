"""ASGI request-body cap for multipart attachment uploads."""

from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings

MULTIPART_OVERHEAD_ALLOWANCE = 128 * 1024


class AttachmentRequestTooLarge(Exception):
    """Multipart body exceeded the file size plus bounded framing allowance."""


class AttachmentUploadBodyLimitMiddleware:
    """Bound upload parser spooling before FastAPI creates an UploadFile."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self._is_attachment_upload(scope):
            await self.app(scope, receive, send)
            return

        maximum_body = settings.attachment_max_size_bytes + MULTIPART_OVERHEAD_ALLOWANCE
        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")
        if content_length is not None:
            try:
                declared_length = int(content_length)
            except ValueError:
                await self._send_too_large(scope, receive, send)
                return
            if declared_length < 0 or declared_length > maximum_body:
                await self._send_too_large(scope, receive, send)
                return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > maximum_body:
                    raise AttachmentRequestTooLarge
            return message

        await self.app(scope, limited_receive, send)

    @staticmethod
    def _is_attachment_upload(scope: Scope) -> bool:
        return (
            scope.get("type") == "http"
            and scope.get("method") == "POST"
            and scope.get("path", "").startswith("/api/v1/organization/requests/")
            and scope.get("path", "").endswith("/attachments")
        )

    @staticmethod
    async def _send_too_large(scope: Scope, receive: Receive, send: Send) -> None:
        from starlette.responses import JSONResponse

        response = JSONResponse(
            status_code=413,
            content={"detail": "Attachment exceeds the configured size limit."},
        )
        await response(scope, receive, send)
