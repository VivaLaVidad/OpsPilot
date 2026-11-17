from app.core.config import Settings


def test_settings_accept_valid_environments() -> None:
    for app_env in ("development", "test"):
        assert Settings(app_env=app_env).app_env == app_env


def test_production_settings_require_an_explicit_database_url() -> None:
    try:
        Settings(app_env="production")
    except ValueError as exc:
        assert "DATABASE_URL must be explicitly configured" in str(exc)
        assert "opspilot_dev" not in str(exc)
    else:
        raise AssertionError("production must require an explicit DATABASE_URL")


def test_production_settings_reject_development_database_password() -> None:
    try:
        Settings(
            app_env="production",
            database_url="postgresql+psycopg://opspilot:opspilot_dev@db.internal/opspilot",
        )
    except ValueError as exc:
        assert "must not use development credentials" in str(exc)
        assert "db.internal" not in str(exc)
        assert "opspilot_dev" not in str(exc)
    else:
        raise AssertionError("production must reject the known development password")


def test_production_settings_accept_explicit_non_development_credentials() -> None:
    settings = Settings(
        app_env="production",
        database_url="postgresql+psycopg://ops_user:private-value@db.internal/opspilot",
    )
    assert settings.app_env == "production"
    assert settings.database_url.endswith("@db.internal/opspilot")


def test_production_settings_accept_database_url_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://ops_user:environment-value@db.internal/opspilot",
    )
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
