"""Typed environment configuration."""

from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

DEVELOPMENT_DATABASE_PASSWORD = "opspilot_dev"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_env: str = "development"
    app_name: str = "OpsPilot API"
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])
    database_url: str = "postgresql+psycopg://opspilot:opspilot_dev@localhost:5432/opspilot"
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout_seconds: int = Field(default=30, ge=1, le=120)

    @field_validator("app_env")
    @classmethod
    def validate_app_env(cls, value: str) -> str:
        allowed = {"development", "test", "production"}
        if value not in allowed:
            raise ValueError(f"APP_ENV must be one of {sorted(allowed)}")
        return value

    @model_validator(mode="after")
    def validate_production_database_url(self) -> "Settings":
        if self.app_env != "production":
            return self
        if "database_url" not in self.model_fields_set:
            raise ValueError("DATABASE_URL must be explicitly configured in production")
        try:
            database_url = make_url(self.database_url)
        except Exception as exc:
            raise ValueError("DATABASE_URL must be a valid database URL") from exc
        if not database_url.username or not database_url.password:
            raise ValueError("Production DATABASE_URL must include explicit credentials")
        if database_url.password == DEVELOPMENT_DATABASE_PASSWORD:
            raise ValueError("Production DATABASE_URL must not use development credentials")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
