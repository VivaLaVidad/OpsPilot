from dataclasses import FrozenInstanceError
from typing import Annotated
from uuid import uuid4

import pytest
from app.api.dependencies.tenant import get_tenant_context
from app.core.config import Settings
from app.security.tenant import (
    TenantContext,
    TenantResolverConfigurationError,
    resolve_development_tenant,
)
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr


def test_development_tenant_resolves_from_explicit_settings() -> None:
    tenant_id = uuid4()
    actor_id = uuid4()
    context = resolve_development_tenant(
        Settings(
            app_env="development",
            development_tenant_id=tenant_id,
            development_actor_id=actor_id,
        )
    )
    assert context == TenantContext(tenant_id, actor_id, "development_config")


def test_development_tenant_fails_closed_when_not_configured() -> None:
    with pytest.raises(TenantResolverConfigurationError, match="not configured"):
        resolve_development_tenant(Settings(app_env="development"))


def test_development_actor_fails_closed_when_not_configured() -> None:
    with pytest.raises(TenantResolverConfigurationError, match="actor ID"):
        resolve_development_tenant(Settings(app_env="development", development_tenant_id=uuid4()))


def test_development_tenant_resolver_rejects_production() -> None:
    settings = Settings(
        app_env="production",
        database_url="postgresql+psycopg://ops_user:private-value@db.internal/opspilot",
        llm_provider="openai_compatible",
        llm_api_key=SecretStr("prod-key"),
        llm_model="gpt-4",
    )
    with pytest.raises(TenantResolverConfigurationError, match="not allowed"):
        resolve_development_tenant(settings)


def test_tenant_context_is_immutable() -> None:
    context = TenantContext(uuid4(), None, "development_config")
    with pytest.raises(FrozenInstanceError):
        context.tenant_id = uuid4()  # type: ignore[misc]


def test_request_body_and_headers_cannot_override_configured_tenant() -> None:
    configured_tenant = uuid4()
    configured_actor = uuid4()
    application = FastAPI()
    application.state.settings = Settings(
        app_env="test",
        development_tenant_id=configured_tenant,
        development_actor_id=configured_actor,
    )

    @application.post("/tenant")
    def read_tenant(
        context: Annotated[TenantContext, Depends(get_tenant_context)],
    ) -> dict[str, str | None]:
        return {"tenant_id": str(context.tenant_id), "actor_id": str(context.actor_id)}

    with TestClient(application) as client:
        response = client.post(
            "/tenant",
            json={"tenant_id": str(uuid4()), "actor_id": str(uuid4())},
            headers={"X-Tenant-ID": str(uuid4()), "X-Actor-ID": str(uuid4())},
        )
    assert response.status_code == 200
    assert response.json()["tenant_id"] == str(configured_tenant)
    assert response.json()["actor_id"] == str(configured_actor)


def test_missing_tenant_configuration_returns_safe_503() -> None:
    application = FastAPI()
    application.state.settings = Settings(app_env="development")

    @application.get("/tenant")
    def read_tenant(
        context: Annotated[TenantContext, Depends(get_tenant_context)],
    ) -> dict[str, str]:
        return {"tenant_id": str(context.tenant_id)}

    from app.core.exceptions import install_exception_handlers

    install_exception_handlers(application)
    with TestClient(application) as client:
        response = client.get("/tenant")
    assert response.status_code == 503
    assert response.json()["code"] == "TENANT_CONTEXT_UNAVAILABLE"
