"""FastAPI router exposing OpsPilot Model Context Protocol (MCP) JSON-RPC endpoint."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.dependencies.tenant import get_tenant_context
from app.db.session import get_db_session
from app.mcp.protocol import JSONRPCResponse
from app.mcp.server import OpsPilotMCPServer
from app.security.tenant import TenantContext

router = APIRouter(prefix="/mcp", tags=["Model Context Protocol (MCP)"])


@router.post(
    "",
    response_model=JSONRPCResponse,
    summary="Model Context Protocol (MCP) JSON-RPC Endpoint",
    description=(
        "Compliant with MCP JSON-RPC 2.0 specification for tool discovery "
        "and safe execution under strict tenant isolation."
    ),
)
def handle_mcp_jsonrpc(
    payload: dict[str, Any],
    db: Annotated[Session, Depends(get_db_session)],
    tenant_context: Annotated[TenantContext, Depends(get_tenant_context)],
) -> JSONRPCResponse:
    server = OpsPilotMCPServer(
        session=db,
        tenant_id=tenant_context.tenant_id,
        actor_id=tenant_context.actor_id,
    )
    return server.handle_request(payload)
