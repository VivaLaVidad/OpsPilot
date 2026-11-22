from uuid import uuid4

from app.core.config import Settings
from pydantic import SecretStr


def test_settings_accept_valid_environments() -> None:
    for app_env in ("development", "test"):
        assert Settings(app_env=app_env).app_env == app_env


def test_production_settings_require_an_explicit_database_url() -> None:
    try:
        Settings(
            app_env="production",
            llm_provider="openai_compatible",
            llm_api_key=SecretStr("prod-key"),
            llm_model="gpt-4",
        )
    except ValueError as exc:
        assert "DATABASE_URL must be explicitly configured" in str(exc)
        assert "opspilot_dev" not in str(exc)
    else:
        raise AssertionError("production must require an explicit DATABASE_URL")


def test_production_settings_reject_fake_llm_provider() -> None:
    try:
        Settings(
            app_env="production",
            database_url="postgresql+psycopg://ops_user:private-value@db.internal/opspilot",
            llm_provider="fake",
        )
    except ValueError as exc:
        assert "LLM_PROVIDER must not be 'fake' in production" in str(exc)
    else:
        raise AssertionError("production must reject fake LLM provider")


def test_production_settings_reject_development_database_password() -> None:
    try:
        Settings(
            app_env="production",
            database_url="postgresql+psycopg://opspilot:opspilot_dev@db.internal/opspilot",
            llm_provider="openai_compatible",
            llm_api_key=SecretStr("prod-key"),
            llm_model="gpt-4",
        )
    except ValueError as exc:
        assert "must not use development credentials" in str(exc)
        assert "db.internal" not in str(exc)
        assert "opspilot_dev" not in str(exc)
    else:
        raise AssertionError("production must reject the known development password")


def test_production_settings_reject_development_tenant_id() -> None:
    try:
        Settings(
            app_env="production",
            database_url="postgresql+psycopg://ops_user:private-value@db.internal/opspilot",
            development_tenant_id=uuid4(),
            llm_provider="openai_compatible",
            llm_api_key=SecretStr("prod-key"),
            llm_model="gpt-4",
        )
    except ValueError as exc:
        assert "DEVELOPMENT_TENANT_ID must not be configured" in str(exc)
    else:
        raise AssertionError("production must reject a development tenant ID")


def test_production_settings_reject_development_actor_id() -> None:
    try:
        Settings(
            app_env="production",
            database_url="postgresql+psycopg://ops_user:private-value@db.internal/opspilot",
            development_actor_id=uuid4(),
            llm_provider="openai_compatible",
            llm_api_key=SecretStr("prod-key"),
            llm_model="gpt-4",
        )
    except ValueError as exc:
        assert "DEVELOPMENT_ACTOR_ID must not be configured" in str(exc)
    else:
        raise AssertionError("production must reject a development actor ID")


def test_production_settings_accept_explicit_non_development_credentials() -> None:
    settings = Settings(
        app_env="production",
        database_url="postgresql+psycopg://ops_user:private-value@db.internal/opspilot",
        llm_provider="openai_compatible",
        llm_api_key=SecretStr("prod-key"),
        llm_model="gpt-4",
    )
    assert settings.app_env == "production"
    assert settings.database_url.endswith("@db.internal/opspilot")


def test_production_settings_accept_database_url_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://ops_user:environment-value@db.internal/opspilot",
    )
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    monkeypatch.setenv("LLM_MODEL", "gpt-4")
    settings = Settings(_env_file=None)
    assert settings.app_env == "production"
    assert "environment-value" in settings.database_url


def test_settings_reject_invalid_environment() -> None:
    try:
        Settings(app_env="staging")
    except ValueError as exc:
        assert "APP_ENV" in str(exc)
    else:
        raise AssertionError("invalid APP_ENV must be rejected")


def test_database_pool_limits_are_validated() -> None:
    try:
        Settings(db_pool_size=0)
    except ValueError:
        pass
    else:
        raise AssertionError("zero pool size must be rejected")
