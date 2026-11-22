from __future__ import annotations

import asyncio
import json

import pytest
from app.agent.factory import build_llm_adapter
from app.agent.llm import FakeLLMAdapter
from app.agent.schemas import AccessIssueUnderstanding, ImpactScope
from app.agent.service import (
    AccessIssueUnderstandingService,
    UnderstandingEmptyResponse,
    UnderstandingInvalidOutput,
    UnderstandingTimeout,
    UnderstandingUnavailable,
)
from app.core.config import Settings
from pydantic import SecretStr, ValidationError

_VALID = {
    "software_identifier": "CRM",
    "error_description": "提示权限不足",
    "impact_scope": "SELF",
    "permission_change_required": True,
    "confidence": 0.93,
    "clarification_required": False,
}


def test_schema_accepts_valid_json_and_preserves_explicit_nulls() -> None:
    payload = {**_VALID, "software_identifier": None}
    result = AccessIssueUnderstanding.model_validate_json(json.dumps(payload), strict=True)
    assert result.software_identifier is None
    assert result.impact_scope is ImpactScope.SELF
    assert result.permission_change_required is True


@pytest.mark.parametrize(
    "update",
    [
        {"software_identifier": None},
        {"error_description": None},
        {"impact_scope": "UNKNOWN"},
        {"permission_change_required": False},
        {"confidence": 0.0},
        {"clarification_required": True},
    ],
)
def test_schema_requires_every_declared_field(update: dict[str, object]) -> None:
    payload = {**_VALID, **update}
    del payload[
        next(
            key
            for key in update
            if key
            in {
                "software_identifier",
                "error_description",
                "impact_scope",
                "permission_change_required",
                "confidence",
                "clarification_required",
            }
        )
    ]
    with pytest.raises(ValidationError):
        AccessIssueUnderstanding.model_validate(payload, strict=True)


@pytest.mark.parametrize(
    "extra",
    [
        {"tenant_id": "tenant-1"},
        {"requester_id": "user-1"},
        {"department_id": "dept-1"},
        {"authorization_scope": "admin"},
        {"tool_name": "grant_access"},
        {"unexpected": True},
    ],
)
def test_schema_forbids_identity_authority_and_unknown_fields(extra: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AccessIssueUnderstanding.model_validate({**_VALID, **extra}, strict=True)


@pytest.mark.parametrize("confidence", [-0.01, 1.01, "0.9", True])
def test_schema_rejects_invalid_confidence(confidence: object) -> None:
    with pytest.raises(ValidationError):
        AccessIssueUnderstanding.model_validate({**_VALID, "confidence": confidence}, strict=True)


@pytest.mark.parametrize(
    "field,value",
    [
        ("software_identifier", 42),
        ("error_description", False),
        ("impact_scope", "EVERYONE"),
        ("permission_change_required", "yes"),
        ("clarification_required", 1),
    ],
)
def test_schema_rejects_wrong_types_without_coercion(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        AccessIssueUnderstanding.model_validate({**_VALID, field: value}, strict=True)


def test_schema_rejects_oversized_text_fields() -> None:
    with pytest.raises(ValidationError):
        AccessIssueUnderstanding.model_validate(
            {**_VALID, "software_identifier": "x" * 121}, strict=True
        )


def test_fake_and_real_provider_share_the_same_json_validation_path() -> None:
    fake = FakeLLMAdapter(json.dumps(_VALID))
    result = asyncio.run(AccessIssueUnderstandingService(fake).understand("无法访问 CRM"))
    assert result == AccessIssueUnderstanding.model_validate_json(json.dumps(_VALID), strict=True)
    assert fake.call_count == 1
    assert fake.last_input == "无法访问 CRM"


def test_invalid_json_fails_closed() -> None:
    with pytest.raises(UnderstandingInvalidOutput):
        asyncio.run(AccessIssueUnderstandingService(FakeLLMAdapter("{bad json")).understand("问题"))


def test_empty_response_has_explicit_domain_error() -> None:
    with pytest.raises(UnderstandingEmptyResponse):
        asyncio.run(AccessIssueUnderstandingService(FakeLLMAdapter("  ")).understand("问题"))


def test_adapter_exception_is_sanitized_to_domain_error() -> None:
    fake = FakeLLMAdapter(error=RuntimeError("provider details with api_key=secret-value"))
    with pytest.raises(UnderstandingUnavailable) as exc_info:
        asyncio.run(AccessIssueUnderstandingService(fake).understand("private employee question"))
    assert "secret-value" not in str(exc_info.value)
    assert "private employee question" not in str(exc_info.value)


def test_fake_delay_can_exercise_service_timeout() -> None:
    fake = FakeLLMAdapter(json.dumps(_VALID), delay_seconds=0.05)
    service = AccessIssueUnderstandingService(fake, timeout_seconds=0.001)
    with pytest.raises(UnderstandingTimeout):
        asyncio.run(service.understand("无法访问 CRM"))
    assert fake.call_count == 1


def test_fake_mode_builds_without_api_key_and_uses_validated_json() -> None:
    settings = Settings(_env_file=None, llm_provider="fake", llm_api_key=None)
    adapter = build_llm_adapter(settings)
    result = asyncio.run(AccessIssueUnderstandingService(adapter).understand("无法访问 CRM"))
    assert isinstance(adapter, FakeLLMAdapter)
    assert result.impact_scope is ImpactScope.UNKNOWN


def test_real_mode_requires_secret_key_and_model() -> None:
    with pytest.raises(ValueError, match="LLM_API_KEY is required"):
        Settings(_env_file=None, llm_provider="openai_compatible")

    settings = Settings(
        _env_file=None,
        llm_provider="openai_compatible",
        llm_api_key=SecretStr("non-empty-test-key"),
        llm_model="test-model",
    )
    assert "non-empty-test-key" not in str(settings.llm_api_key)
    assert "non-empty-test-key" not in repr(settings)


def test_empty_employee_input_is_rejected_before_adapter_call() -> None:
    fake = FakeLLMAdapter(json.dumps(_VALID))
    with pytest.raises(ValueError):
        asyncio.run(AccessIssueUnderstandingService(fake).understand("  \n "))
    assert fake.call_count == 0
