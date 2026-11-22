"""Typed environment configuration."""

from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import (
    AnyHttpUrl,
    Field,
    SecretStr,
    TypeAdapter,
    field_validator,
    model_validator,
)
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
    development_tenant_id: UUID | None = None
    development_actor_id: UUID | None = None
    it_support_department_id: UUID | None = None
    llm_provider: Literal["fake", "openai_compatible"] = "fake"
    llm_api_key: SecretStr | None = None
    llm_base_url: AnyHttpUrl = Field(
        default_factory=lambda: TypeAdapter(AnyHttpUrl).validate_python("https://api.openai.com/v1")
    )
    llm_model: str | None = None
    llm_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    llm_response_mode: Literal["json_object", "prompt_only"] = "json_object"
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_max_output_tokens: int | None = Field(default=None, gt=0, le=4096)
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
        if self.llm_provider == "openai_compatible":
            if self.llm_api_key is None or not self.llm_api_key.get_secret_value().strip():
                raise ValueError("LLM_API_KEY is required for openai_compatible mode")
            if self.llm_model is None or not self.llm_model.strip():
                raise ValueError("LLM_MODEL is required for openai_compatible mode")
        if self.app_env == "production" and self.development_tenant_id is not None:
            raise ValueError("DEVELOPMENT_TENANT_ID must not be configured in production")
        if self.app_env == "production" and self.development_actor_id is not None:
            raise ValueError("DEVELOPMENT_ACTOR_ID must not be configured in production")
        if self.app_env == "production" and self.llm_provider == "fake":
            raise ValueError("LLM_PROVIDER must not be 'fake' in production")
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
