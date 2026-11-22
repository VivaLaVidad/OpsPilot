"""Validate untrusted model output before exposing structured issue facts."""

from __future__ import annotations

import asyncio
import logging
import time
from uuid import UUID

from pydantic import ValidationError

from app.agent.llm import (
    LLMAdapter,
    LLMAdapterAuthError,
    LLMAdapterConnectionError,
    LLMAdapterEmptyResponse,
    LLMAdapterError,
    LLMAdapterProviderError,
    LLMAdapterRateLimitError,
    LLMAdapterTimeout,
)
from app.agent.schemas import AccessIssueUnderstanding

logger = logging.getLogger(__name__)


class AccessIssueUnderstandingError(Exception):
    """Base domain error for issue-understanding failures."""

    error_category: str = "understanding_error"

    def __init__(
        self,
        message: str,
        *,
        error_category: str | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        if error_category is not None:
            self.error_category = error_category
        self.http_status = http_status


class UnderstandingTimeout(AccessIssueUnderstandingError):
    """The adapter did not return before the application deadline."""

    error_category: str = "timeout"


class UnderstandingEmptyResponse(AccessIssueUnderstandingError):
    """The adapter returned an empty response."""

    error_category: str = "empty_response"


class UnderstandingInvalidOutput(AccessIssueUnderstandingError):
    """The raw response was not valid JSON matching the strict schema."""

    error_category: str = "invalid_output"


class UnderstandingUnavailable(AccessIssueUnderstandingError):
    """The model provider failed or could not be reached."""

    error_category: str = "provider_error"


class UnderstandingRateLimit(UnderstandingUnavailable):
    """The model provider returned rate limit (HTTP 429)."""

    error_category: str = "rate_limit"


class UnderstandingAuthError(UnderstandingUnavailable):
    """The model provider returned authentication failure (HTTP 401/403)."""

    error_category: str = "auth"


class UnderstandingConnectionError(UnderstandingUnavailable):
    """The model endpoint could not be reached."""

    error_category: str = "connection"


class UnderstandingProviderError(UnderstandingUnavailable):
    """The provider returned a 5xx or server error."""

    error_category: str = "provider_error"


class AccessIssueUnderstandingService:
    """Call an adapter and enforce one shared, fail-closed Pydantic boundary."""

    def __init__(self, adapter: LLMAdapter, *, timeout_seconds: float = 30.0) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self._adapter = adapter
        self._timeout_seconds = timeout_seconds

    def _log_event(
        self,
        workflow_execution_id: UUID | None,
        provider: str,
        model: str,
        error_category: str | None,
        start_time: float,
        *,
        http_status: int | None = None,
    ) -> None:
        duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
        outcome = "failure" if error_category else "success"
        wf_str = str(workflow_execution_id) if workflow_execution_id else "none"
        category_str = error_category or "none"
        status_str = str(http_status) if http_status is not None else "none"
        extra_dict = {
            "workflow_execution_id": str(workflow_execution_id) if workflow_execution_id else None,
            "provider": provider,
            "model": model,
            "operation": "understand_issue",
            "duration_ms": duration_ms,
            "outcome": outcome,
            "error_category": error_category,
            "http_status": http_status,
        }
        if outcome == "success":
            logger.info(
                "issue_understanding operation=understand_issue workflow_execution_id=%s "
                "provider=%s model=%s duration_ms=%.2f outcome=success error_category=none "
                "http_status=none",
                wf_str,
                provider,
                model,
                duration_ms,
                extra=extra_dict,
            )
        else:
            logger.warning(
                "issue_understanding operation=understand_issue workflow_execution_id=%s "
                "provider=%s model=%s duration_ms=%.2f outcome=failure error_category=%s "
                "http_status=%s",
                wf_str,
                provider,
                model,
                duration_ms,
                category_str,
                status_str,
                extra=extra_dict,
            )

    async def understand(
        self, text: str, *, workflow_execution_id: UUID | None = None
    ) -> AccessIssueUnderstanding:
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError("employee issue must contain 1 to 4000 characters")

        start_time = time.perf_counter()
        provider = getattr(self._adapter, "provider", "unknown")
        model = getattr(self._adapter, "model", getattr(self._adapter, "_model", "unknown"))

        try:
            raw = await asyncio.wait_for(
                self._adapter.understand(text), timeout=self._timeout_seconds
            )
        except (LLMAdapterTimeout, TimeoutError) as exc:
            status = getattr(exc, "status_code", None)
            self._log_event(
                workflow_execution_id, provider, model, "timeout", start_time, http_status=status
            )
            raise UnderstandingTimeout(
                "Issue understanding timed out", http_status=status
            ) from None
        except LLMAdapterRateLimitError as exc:
            status = getattr(exc, "status_code", None) or 429
            self._log_event(
                workflow_execution_id, provider, model, "rate_limit", start_time, http_status=status
            )
            raise UnderstandingRateLimit(
                "Issue understanding rate limit exceeded", http_status=status
            ) from None
        except LLMAdapterAuthError as exc:
            status = getattr(exc, "status_code", None)
            self._log_event(
                workflow_execution_id, provider, model, "auth", start_time, http_status=status
            )
            raise UnderstandingAuthError(
                "Issue understanding authentication failed", http_status=status
            ) from None
        except LLMAdapterConnectionError as exc:
            status = getattr(exc, "status_code", None)
            self._log_event(
                workflow_execution_id, provider, model, "connection", start_time, http_status=status
            )
            raise UnderstandingConnectionError(
                "Issue understanding connection failed", http_status=status
            ) from None
        except LLMAdapterProviderError as exc:
            status = getattr(exc, "status_code", None)
            self._log_event(
                workflow_execution_id,
                provider,
                model,
                "provider_error",
                start_time,
                http_status=status,
            )
            raise UnderstandingProviderError(
                "Issue understanding provider failed", http_status=status
            ) from None
        except LLMAdapterEmptyResponse as exc:
            status = getattr(exc, "status_code", None)
            self._log_event(
                workflow_execution_id,
                provider,
                model,
                "empty_response",
                start_time,
                http_status=status,
            )
            raise UnderstandingEmptyResponse(
                "Model returned an empty response", http_status=status
            ) from None
        except LLMAdapterError as exc:
            status = getattr(exc, "status_code", None)
            self._log_event(
                workflow_execution_id,
                provider,
                model,
                "provider_error",
                start_time,
                http_status=status,
            )
            raise UnderstandingUnavailable(
                "Issue understanding provider failed", http_status=status
            ) from None
        except Exception:
            self._log_event(workflow_execution_id, provider, model, "provider_error", start_time)
            raise UnderstandingUnavailable("Issue understanding provider failed") from None

        if not isinstance(raw, str):
            self._log_event(workflow_execution_id, provider, model, "invalid_output", start_time)
            raise UnderstandingInvalidOutput("Model output did not match the required schema")
        if not raw.strip():
            self._log_event(workflow_execution_id, provider, model, "empty_response", start_time)
            raise UnderstandingEmptyResponse("Model returned an empty response")

        try:
            result = AccessIssueUnderstanding.model_validate_json(raw, strict=True)
            self._log_event(workflow_execution_id, provider, model, None, start_time)
            return result
        except (ValidationError, ValueError):
            self._log_event(workflow_execution_id, provider, model, "invalid_output", start_time)
            raise UnderstandingInvalidOutput(
                "Model output did not match the required schema"
            ) from None

    async def aclose(self) -> None:
        """Release optional adapter resources, such as an async HTTP client."""
        close = getattr(self._adapter, "aclose", None)
        if close is not None:
            await close()
