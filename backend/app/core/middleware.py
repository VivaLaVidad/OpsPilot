"""Pure ASGI request ID and HTTP lifecycle logging middleware."""

import re
import time
from typing import Any
from uuid import uuid4

from app.core.logging_context import reset_request_id, set_request_id
from app.core.logging_setup import get_logger

REQUEST_ID_HEADER = b"x-request-id"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$", re.ASCII)
logger = get_logger("opspilot.http")


def _log_safely(level: str, event: str, **fields: Any) -> None:
    try:
        getattr(logger, level)(event, **fields)
    except Exception:
        # Observability failures must not break request processing.
        return


def _request_id_from_headers(headers: list[tuple[bytes, bytes]]) -> str:
    raw = next((value for key, value in headers if key.lower() == REQUEST_ID_HEADER), None)
    if raw is not None:
        try:
            candidate = raw.decode("ascii")
        except UnicodeDecodeError:
            candidate = ""
        if _VALID_REQUEST_ID.fullmatch(candidate):
            return candidate
    return str(uuid4())


def _safe_path(scope: dict[str, Any]) -> str:
    path = scope.get("path", "/")
    if not isinstance(path, str):
        return "/"
    return "".join(char for char in path if char.isprintable())[:2048] or "/"


class RequestContextMiddleware:
    """Set request context for the full ASGI response, including streaming bodies."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request_id = _request_id_from_headers(scope.get("headers", []))
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        token = set_request_id(request_id)
        started_at = time.perf_counter()
        method = scope.get("method", "UNKNOWN")
        path = _safe_path(scope)
        status_code: int | None = None
        _log_safely("info", "http.request.started", method=method, path=path)

        async def send_with_request_id(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != REQUEST_ID_HEADER
                ]
                headers.append((REQUEST_ID_HEADER, request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except BaseException:
            duration_ms = (time.perf_counter() - started_at) * 1000
            _log_safely(
                "warning",
                "http.request.failed",
                method=method,
                path=path,
                status_code=status_code or 500,
                duration_ms=round(duration_ms, 3),
            )
            raise
        else:
            duration_ms = (time.perf_counter() - started_at) * 1000
            _log_safely(
                "info",
                "http.request.completed",
                method=method,
                path=path,
                status_code=status_code or 500,
                duration_ms=round(duration_ms, 3),
            )
        finally:
            reset_request_id(token)
