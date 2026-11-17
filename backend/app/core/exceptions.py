"""Small, stable HTTP error response handlers."""

from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging_setup import get_logger

logger = get_logger("opspilot.exceptions")

PUBLIC_ERROR_MESSAGES = {
    "DEPENDENCY_UNAVAILABLE": "Database is unavailable",
}
HTTP_STATUS_MESSAGES = {
    400: "Bad request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not found",
    405: "Method not allowed",
    409: "Conflict",
    413: "Payload too large",
    415: "Unsupported media type",
    429: "Too many requests",
}


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", None) or str(uuid4())


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail_code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
        if exc.status_code >= 500 and detail_code not in PUBLIC_ERROR_MESSAGES:
            code = "INTERNAL_SERVER_ERROR"
            message = "Internal server error"
        elif detail_code in PUBLIC_ERROR_MESSAGES:
            code = str(detail_code)
            message = PUBLIC_ERROR_MESSAGES[code]
        else:
            code = f"HTTP_{exc.status_code}"
            message = HTTP_STATUS_MESSAGES.get(exc.status_code, "Request failed")
        request_id = _request_id(request)
        headers = dict(exc.headers or {})
        headers["X-Request-ID"] = request_id
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": code, "message": message, "request_id": request_id},
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request_id = _request_id(request)
        try:
            logger.bind(request_id=request_id).warning(
                "http.request.validation_failed",
                method=request.method,
                path=request.url.path,
                error_count=len(exc.errors()),
            )
        except Exception:
            pass
        # Keep FastAPI's 422 semantics while omitting submitted input values.
        details: list[dict[str, Any]] = [
            {
                "loc": error.get("loc", []),
                "msg": error.get("msg", "Invalid value"),
                "type": error.get("type", ""),
            }
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "code": "VALIDATION_ERROR",
                "message": "Request validation failed",
                "request_id": request_id,
                "details": details,
            },
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        request_id = _request_id(request)
        try:
            logger.bind(request_id=request_id).error(
                "http.exception.unhandled",
                method=request.method,
                path=request.url.path,
                exception_type=type(exc).__name__,
                exc_info=(type(exc), exc, exc.__traceback__),
            )
        except Exception:
            pass
        return JSONResponse(
            status_code=500,
            content={
                "code": "INTERNAL_SERVER_ERROR",
                "message": "Internal server error",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )
