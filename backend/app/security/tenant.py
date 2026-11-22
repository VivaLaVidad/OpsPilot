"""Trusted tenant context and development-only tenant resolution."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from app.core.config import Settings


class TenantResolverConfigurationError(RuntimeError):
    """The server cannot safely determine a tenant for this request."""


@dataclass(frozen=True)
class TenantContext:
    tenant_id: UUID
    actor_id: UUID | None
    source: Literal["development_config", "verified_auth"]


def resolve_development_tenant(settings: Settings) -> TenantContext:
    """Resolve the explicit dev tenant; verified_auth is intentionally not implemented."""
    if settings.app_env not in {"development", "test"}:
        raise TenantResolverConfigurationError(
            "Development tenant resolution is not allowed in this environment"
        )
    if settings.development_tenant_id is None:
        raise TenantResolverConfigurationError("Development tenant ID is not configured")
    if settings.development_actor_id is None:
        raise TenantResolverConfigurationError("Development actor ID is not configured")
    return TenantContext(
        tenant_id=settings.development_tenant_id,
        actor_id=settings.development_actor_id,
        source="development_config",
    )
