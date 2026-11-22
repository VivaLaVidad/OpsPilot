"""Raw-text adapters for deterministic tests and optional OpenAI-compatible APIs."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Protocol

from pydantic import SecretStr

from app.agent.prompts import ACCESS_ISSUE_SYSTEM_PROMPT

logger = logging.getLogger(__name__)


class LLMAdapterError(Exception):
    """Base class for sanitized provider boundary failures."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class LLMAdapterTimeout(LLMAdapterError):
    """The model request exceeded its configured timeout."""


class LLMAdapterConnectionError(LLMAdapterError):
    """The model endpoint could not be reached."""


class LLMAdapterRateLimitError(LLMAdapterError):
    """The provider rate limit (HTTP 429) was reached."""


class LLMAdapterAuthError(LLMAdapterError):
    """Authentication or authorization failed (HTTP 401/403)."""


class LLMAdapterProviderError(LLMAdapterError):
    """The provider rejected or failed to process the request."""


class LLMAdapterEmptyResponse(LLMAdapterError):
    """The provider returned no textual completion."""


class LLMAdapter(Protocol):
    async def understand(self, text: str) -> str:
        """Return raw, unvalidated JSON text for a single employee issue."""


_DEFAULT_FAKE_RESPONSE = json.dumps(
    {
        "software_identifier": None,
        "error_description": None,
        "impact_scope": "UNKNOWN",
        "permission_change_required": False,
        "confidence": 0.0,
        "clarification_required": True,
    }
)


class FakeLLMAdapter:
    """Deterministic raw-output adapter that never performs network requests."""

    provider: str = "fake"
    model: str = "fake-issue-model"

    def __init__(
        self,
        response: str = _DEFAULT_FAKE_RESPONSE,
        *,
        error: Exception | None = None,
        delay_seconds: float = 0.0,
    ) -> None:
        if delay_seconds < 0:
            raise ValueError("delay_seconds must be non-negative")
        self._response = response
        self._error = error
        self._delay_seconds = delay_seconds
        self.call_count = 0
        self.last_input: str | None = None

    async def understand(self, text: str) -> str:
        self.call_count += 1
        self.last_input = text
        if self._delay_seconds:
            await asyncio.sleep(self._delay_seconds)
        if self._error is not None:
            raise self._error
        return self._response


class OpenAICompatibleLLMAdapter:
    """Async chat-completions adapter using optional OpenAI SDK 2.x.

    This uses JSON mode when configured. JSON mode is not JSON Schema constrained output;
    every provider response still passes through the application's Pydantic validation.
    """

    provider: str = "openai_compatible"

    @property
    def model(self) -> str:
        return self._model

    def __init__(
        self,
        *,
        api_key: SecretStr,
        base_url: str,
        model: str,
        timeout_seconds: float,
        response_mode: str = "json_object",
        temperature: float = 0.0,
        max_output_tokens: int | None = None,
        http_client: Any | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if response_mode not in {"json_object", "prompt_only"}:
            raise ValueError("response_mode must be json_object or prompt_only")
        if temperature < 0.0 or temperature > 2.0:
            raise ValueError("temperature must be between 0.0 and 2.0")
        if max_output_tokens is not None and max_output_tokens <= 0:
            raise ValueError("max_output_tokens must be positive")
        try:
            from openai import (
                APIConnectionError,
                APIError,
                APITimeoutError,
                AsyncOpenAI,
                AuthenticationError,
                PermissionDeniedError,
                RateLimitError,
            )
        except ImportError as exc:
            raise RuntimeError(
                "Install OpsPilot's optional 'llm' extra to use this adapter"
            ) from exc

        # The SDK's DEBUG request-options message includes the complete prompt payload.
        # Keep that namespace above DEBUG so employee text and credentials cannot be logged.
        minimum_sdk_level = max(logging.INFO, logging.getLogger().getEffectiveLevel())
        sdk_logger = logging.getLogger("openai")
        if sdk_logger.level == logging.NOTSET or sdk_logger.level < minimum_sdk_level:
            sdk_logger.setLevel(minimum_sdk_level)
        # The SDK emits request options from this module's explicitly configured logger.
        base_client_logger = logging.getLogger("openai._base_client")
        if (
            base_client_logger.level == logging.NOTSET
            or base_client_logger.level < minimum_sdk_level
        ):
            base_client_logger.setLevel(minimum_sdk_level)
        self._timeout_error: type[BaseException] = APITimeoutError
        self._connection_error: type[BaseException] = APIConnectionError
        self._rate_limit_error: type[BaseException] = RateLimitError
        self._auth_errors: tuple[type[BaseException], ...] = (
            AuthenticationError,
            PermissionDeniedError,
        )
        self._api_error: type[BaseException] = APIError
        self._model = model
        self._response_mode = response_mode
        self._temperature = temperature
        self._max_output_tokens = max_output_tokens
        self._client: Any = AsyncOpenAI(
            api_key=api_key.get_secret_value(),
            base_url=base_url,
            timeout=timeout_seconds,
            max_retries=0,
            http_client=http_client,
        )

    async def understand(self, text: str) -> str:
        messages = [
            {"role": "system", "content": ACCESS_ISSUE_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps({"employee_issue": text}, ensure_ascii=False)},
        ]
        request: dict[str, object] = {
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
        }
        if self._max_output_tokens is not None:
            request["max_tokens"] = self._max_output_tokens
        if self._response_mode == "json_object":
            request["response_format"] = {"type": "json_object"}

        try:
            response = await self._client.chat.completions.create(**request)
        except self._timeout_error:
            raise LLMAdapterTimeout("LLM request timed out") from None
        except self._rate_limit_error as exc:
            raw_status = getattr(exc, "status_code", None)
            status = int(raw_status) if isinstance(raw_status, int) else None
            raise LLMAdapterRateLimitError(
                "LLM provider rate limit exceeded", status_code=status or 429
            ) from None
        except self._auth_errors as exc:
            raw_status = getattr(exc, "status_code", None)
            status = int(raw_status) if isinstance(raw_status, int) else None
            raise LLMAdapterAuthError(
                "LLM provider authentication failed", status_code=status
            ) from None
        except self._connection_error:
            raise LLMAdapterConnectionError("LLM endpoint is unavailable") from None
        except self._api_error as exc:
            raw_status = getattr(exc, "status_code", None)
            status = int(raw_status) if isinstance(raw_status, int) else None
            raise LLMAdapterProviderError(
                "LLM provider request failed", status_code=status
            ) from None

        if not response.choices:
            raise LLMAdapterEmptyResponse("LLM provider returned no completion")
        content = response.choices[0].message.content
        if not isinstance(content, str) or not content.strip():
            raise LLMAdapterEmptyResponse("LLM provider returned no textual completion")
        return content

    async def aclose(self) -> None:
        """Close the SDK client and its HTTP transport."""
        await self._client.close()
