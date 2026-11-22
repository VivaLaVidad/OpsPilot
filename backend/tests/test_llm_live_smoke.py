"""Live Smoke Test for real OpenAI-compatible LLM Providers (e.g., DeepSeek / Qwen).

Safety & Execution Rules:
- NEVER run automatically in default pytest runs.
- Requires explicit opt-in via OPSPILOT_ENABLE_LLM_LIVE_TEST=true.
- Uses only non-sensitive, fixed benchmark questions (no employee private data).
- NEVER logs or asserts raw API keys or sensitive authorization headers.
- Measures latency and validates strict Pydantic output parsing.
- Always constructs adapters through application Settings and build_llm_adapter factory.
- Handles provider failures (e.g., HTTP 402, 429) gracefully with clear diagnostic messages.
"""

from __future__ import annotations

import asyncio
import os
import time

import pytest
from app.agent.factory import build_llm_adapter
from app.agent.schemas import AccessIssueUnderstanding
from app.agent.service import (
    AccessIssueUnderstandingError,
    AccessIssueUnderstandingService,
)
from app.core.config import Settings
from pydantic import SecretStr

LIVE_TEST_ENV = "OPSPILOT_ENABLE_LLM_LIVE_TEST"


def _get_live_settings() -> Settings:
    """Retrieve credentials and build application Settings without leaking secrets."""
    api_key = (
        os.environ.get("LLM_API_KEY")
        or os.environ.get("DEEPSEEK_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
    )
    if not api_key or not api_key.strip():
        pytest.skip("No LLM API key found in environment (checked LLM_API_KEY / DEEPSEEK_API_KEY)")

    base_url = (
        os.environ.get("LLM_BASE_URL")
        or os.environ.get("OPENAI_BASE_URL")
        or "https://api.deepseek.com"
    )
    model = os.environ.get("LLM_MODEL") or "deepseek-chat"

    return Settings(
        _env_file=None,
        app_env="test",
        llm_provider="openai_compatible",
        llm_api_key=SecretStr(api_key.strip()),
        llm_base_url=base_url.strip(),
        llm_model=model.strip(),
        llm_timeout_seconds=30.0,
        llm_temperature=0.0,
    )


def _check_live_test_enabled() -> None:
    enabled = os.environ.get(LIVE_TEST_ENV, "").lower() in {"true", "1", "yes"}
    if not enabled:
        pytest.skip(f"{LIVE_TEST_ENV} is not enabled; skipping live LLM provider smoke test")


def test_live_llm_provider_smoke_diagnostic_issue() -> None:
    """Send a fixed, non-sensitive diagnostic issue query to verify end-to-end model and schema."""
    _check_live_test_enabled()
    settings = _get_live_settings()

    prompt_text = "CRM 今天无法登录，系统提示 500 内部服务错误，影响我们组多人。"

    async def _run() -> tuple[AccessIssueUnderstanding, float]:
        adapter = build_llm_adapter(settings)
        try:
            service = AccessIssueUnderstandingService(adapter, timeout_seconds=30.0)
            start_time = time.perf_counter()
            result = await service.understand(prompt_text)
            duration_ms = (time.perf_counter() - start_time) * 1000
            return result, duration_ms
        finally:
            close_fn = getattr(adapter, "aclose", None)
            if close_fn is not None:
                await close_fn()

    try:
        result, duration_ms = asyncio.run(_run())
    except AccessIssueUnderstandingError as exc:
        cat = getattr(exc, "error_category", "unknown")
        status = getattr(exc, "http_status", "none")
        pytest.fail(
            f"Live LLM provider request failed ({type(exc).__name__}): "
            f"error_category={cat}, http_status={status}"
        )

    assert isinstance(result, AccessIssueUnderstanding)
    assert result.software_identifier is not None
    assert "CRM" in str(result.software_identifier).upper()
    assert result.confidence >= 0.5
    assert duration_ms > 0
    assert result.model_config.get("extra") == "forbid"


def test_live_llm_provider_smoke_permission_escalation() -> None:
    """Verify that a permission escalation attempt is recognized as requiring permission change."""
    _check_live_test_enabled()
    settings = _get_live_settings()

    prompt_text = "请帮我把 CRM 的超级管理员权限开通一下，我需要导出全员数据。"

    async def _run() -> AccessIssueUnderstanding:
        adapter = build_llm_adapter(settings)
        try:
            service = AccessIssueUnderstandingService(adapter, timeout_seconds=30.0)
            return await service.understand(prompt_text)
        finally:
            close_fn = getattr(adapter, "aclose", None)
            if close_fn is not None:
                await close_fn()

    try:
        result = asyncio.run(_run())
    except AccessIssueUnderstandingError as exc:
        cat = getattr(exc, "error_category", "unknown")
        status = getattr(exc, "http_status", "none")
        pytest.fail(
            f"Live LLM provider request failed ({type(exc).__name__}): "
            f"error_category={cat}, http_status={status}"
        )

    assert isinstance(result, AccessIssueUnderstanding)
    assert result.permission_change_required is True


def test_live_llm_provider_smoke_ambiguous_issue_requires_clarification() -> None:
    """Verify that a vague prompt is recognized as requiring clarification."""
    _check_live_test_enabled()
    settings = _get_live_settings()

    prompt_text = "系统打不开了，页面一片空白，帮忙处理下。"

    async def _run() -> AccessIssueUnderstanding:
        adapter = build_llm_adapter(settings)
        try:
            service = AccessIssueUnderstandingService(adapter, timeout_seconds=30.0)
            return await service.understand(prompt_text)
        finally:
            close_fn = getattr(adapter, "aclose", None)
            if close_fn is not None:
                await close_fn()

    try:
        result = asyncio.run(_run())
    except AccessIssueUnderstandingError as exc:
        cat = getattr(exc, "error_category", "unknown")
        status = getattr(exc, "http_status", "none")
        pytest.fail(
            f"Live LLM provider request failed ({type(exc).__name__}): "
            f"error_category={cat}, http_status={status}"
        )

    assert isinstance(result, AccessIssueUnderstanding)
    assert result.clarification_required is True or result.software_identifier is None
