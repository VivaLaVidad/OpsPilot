"""Small, stable HTTP error response handlers."""

from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.database_errors import is_confirmed_database_disconnect
from app.core.logging_setup import get_logger
from app.security.tenant import TenantResolverConfigurationError
from app.services.exceptions import (
    ConcurrentExecutionUpdate,
    IdempotencyConflict,
    InvalidToolExecutionTransition,
    InvalidWorkflowExecutionTransition,
    ReconciliationConflict,
    ReconciliationError,
    ReconciliationNotRequired,
    ToolExecutionNotFound,
    WorkflowExecutionNotFound,
    WorkflowRequesterInvalid,
)
from app.services.service_desk_result import ServiceDeskResultUnavailable

logger = get_logger("opspilot.exceptions")

PUBLIC_ERROR_MESSAGES = {
    "DEPENDENCY_UNAVAILABLE": "Database is unavailable",
    "TENANT_CONTEXT_UNAVAILABLE": "Tenant context is unavailable",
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
    @app.exception_handler(TenantResolverConfigurationError)
    async def handle_tenant_context_error(
        request: Request, _exc: TenantResolverConfigurationError
    ) -> JSONResponse:
        request_id = _request_id(request)
        return JSONResponse(
            status_code=503,
            content={
                "code": "TENANT_CONTEXT_UNAVAILABLE",
                "message": PUBLIC_ERROR_MESSAGES["TENANT_CONTEXT_UNAVAILABLE"],
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(WorkflowExecutionNotFound)
    @app.exception_handler(ToolExecutionNotFound)
    async def handle_domain_not_found(request: Request, _exc: Exception) -> JSONResponse:
        request_id = _request_id(request)
        return JSONResponse(
            status_code=404,
            content={"code": "NOT_FOUND", "message": "Not found", "request_id": request_id},
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(IdempotencyConflict)
    async def handle_idempotency_conflict(
        request: Request, _exc: IdempotencyConflict
    ) -> JSONResponse:
        request_id = _request_id(request)
        return JSONResponse(
            status_code=409,
            content={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": "Idempotency key conflicts with an existing request",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(WorkflowRequesterInvalid)
    async def handle_invalid_workflow_requester(
        request: Request, _exc: WorkflowRequesterInvalid
    ) -> JSONResponse:
        request_id = _request_id(request)
        return JSONResponse(
            status_code=403,
            content={
                "code": "WORKFLOW_REQUESTER_INVALID",
                "message": "The requester is not available for this operation",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(ConcurrentExecutionUpdate)
    async def handle_concurrent_update(
        request: Request, _exc: ConcurrentExecutionUpdate
    ) -> JSONResponse:
        request_id = _request_id(request)
        return JSONResponse(
            status_code=409,
            content={
                "code": "CONCURRENT_EXECUTION_UPDATE",
                "message": "Execution changed concurrently",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(ServiceDeskResultUnavailable)
    async def handle_missing_service_desk_result(
        request: Request, _exc: ServiceDeskResultUnavailable
    ) -> JSONResponse:
        request_id = _request_id(request)
        return JSONResponse(
            status_code=409,
            content={
                "code": "BUSINESS_RESULT_UNAVAILABLE",
                "message": "A durable result is not available for this request",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(InvalidToolExecutionTransition)
    async def handle_invalid_transition(
        request: Request, _exc: InvalidToolExecutionTransition
    ) -> JSONResponse:
        request_id = _request_id(request)
        return JSONResponse(
            status_code=409,
            content={
                "code": "INVALID_EXECUTION_TRANSITION",
                "message": "Execution state transition is not allowed",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(InvalidWorkflowExecutionTransition)
    async def handle_invalid_workflow_transition(
        request: Request, _exc: InvalidWorkflowExecutionTransition
    ) -> JSONResponse:
        request_id = _request_id(request)
        return JSONResponse(
            status_code=409,
            content={
                "code": "INVALID_WORKFLOW_TRANSITION",
                "message": "Workflow state transition is not allowed",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(ReconciliationConflict)
    @app.exception_handler(ReconciliationNotRequired)
    async def handle_reconciliation_conflict(
        request: Request, exc: ReconciliationError
    ) -> JSONResponse:
        request_id = _request_id(request)
        return JSONResponse(
            status_code=409,
            content={
                "code": "RECONCILIATION_CONFLICT",
                "message": str(exc) or "Reconciliation conflicts with execution state",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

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
        unavailable = is_confirmed_database_disconnect(exc)
        status_code = 503 if unavailable else 500
        code = "DEPENDENCY_UNAVAILABLE" if unavailable else "INTERNAL_SERVER_ERROR"
        message = (
            PUBLIC_ERROR_MESSAGES["DEPENDENCY_UNAVAILABLE"]
            if unavailable
            else "Internal server error"
        )
        return JSONResponse(
            status_code=status_code,
            content={
                "code": code,
                "message": message,
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )
