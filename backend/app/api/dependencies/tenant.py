"""FastAPI dependency for the trusted tenant context."""

from fastapi import Request

from app.core.config import Settings
from app.security.tenant import TenantContext, resolve_development_tenant


def get_tenant_context(request: Request) -> TenantContext:
    """Resolve the tenant from server-owned app settings, never request input."""
    settings: Settings = request.app.state.settings
    return resolve_development_tenant(settings)
