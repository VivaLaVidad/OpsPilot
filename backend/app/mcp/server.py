"""Model Context Protocol (MCP) server implementation for OpsPilot."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.agent.tools.service_status import (
    MockServiceStatusTool,
    ServiceStatusQuery,
)
from app.knowledge.service import ITSOPKnowledgeService
from app.mcp.protocol import (
    InitializeResult,
    JSONRPCError,
    JSONRPCRequest,
    JSONRPCResponse,
    ServerCapabilities,
    ToolCallContent,
    ToolCallResult,
    ToolDefinition,
    ToolListResult,
)
from app.repositories.audit_log import AuditLogRepository


class OpsPilotMCPServer:
    """Enterprise MCP Server providing standardized tool discovery and execution.

    All tool invocations are strictly isolated by tenant_id.
    """

    def __init__(
        self,
        session: Session,
        tenant_id: UUID,
        actor_id: UUID | None = None,
    ) -> None:
        self.session = session
        self.tenant_id = tenant_id
        self.actor_id = actor_id
        self.knowledge_service = ITSOPKnowledgeService(session, tenant_id)
        self.status_tool = MockServiceStatusTool()

    def get_tool_definitions(self) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name="query_service_status",
                description="Query operational status and incident summary of internal services.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "software_identifier": {
                            "type": "string",
                            "enum": ["CRM", "BUILD_CONSOLE"],
                            "description": "Identifier of the target enterprise service.",
                        }
                    },
                    "required": ["software_identifier"],
                },
            ),
            ToolDefinition(
                name="search_it_sop",
                description=(
                    "Search enterprise SOPs by semantic keywords within the current tenant."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "User question or keywords about IT troubleshooting.",
                        },
                        "limit": {
                            "type": "integer",
                            "default": 3,
                            "description": "Maximum number of relevant SOP chunks to return.",
                        },
                    },
                    "required": ["query"],
                },
            ),
            ToolDefinition(
                name="grounded_it_answer",
                description=(
                    "Generate a grounded, verifiable answer for IT issues based on official SOPs."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "User question regarding IT service desk procedures.",
                        }
                    },
                    "required": ["query"],
                },
            ),
        ]

    def handle_request(self, request_payload: dict[str, Any] | JSONRPCRequest) -> JSONRPCResponse:
        """Process incoming JSON-RPC 2.0 request and return compliant JSONRPCResponse."""
        if isinstance(request_payload, dict):
            try:
                request = JSONRPCRequest.model_validate(request_payload)
            except Exception as e:
                return JSONRPCResponse(
                    id=request_payload.get("id"),
                    error=JSONRPCError(code=-32600, message=f"Invalid Request: {e}"),
                )
        else:
            request = request_payload

        req_id = request.id
        method = request.method
        params = request.params or {}

        try:
            if method == "initialize":
                init_result = InitializeResult(
                    protocolVersion="2024-11-05",
                    capabilities=ServerCapabilities(),
                )
                return JSONRPCResponse(id=req_id, result=init_result.model_dump())

            if method == "ping":
                return JSONRPCResponse(id=req_id, result={})

            if method == "tools/list":
                tools_result = ToolListResult(tools=self.get_tool_definitions())
                return JSONRPCResponse(id=req_id, result=tools_result.model_dump())

            if method == "tools/call":
                name = params.get("name")
                arguments = params.get("arguments", {})
                call_result = self._execute_tool(name, arguments)
                self._record_audit(name or "unknown", arguments, call_result.isError)
                return JSONRPCResponse(id=req_id, result=call_result.model_dump())

            return JSONRPCResponse(
                id=req_id,
                error=JSONRPCError(code=-32601, message=f"Method '{method}' not found"),
            )
        except Exception as exc:
            return JSONRPCResponse(
                id=req_id,
                error=JSONRPCError(code=-32603, message=f"Internal error: {exc}"),
            )

    def _record_audit(self, name: str, arguments: dict[str, Any], is_error: bool) -> None:
        if not self.actor_id:
            return
        try:
            repo = AuditLogRepository(self.session, self.tenant_id)
            repo.create(
                actor_id=self.actor_id,
                action=f"mcp.tool_call.{name}",
                resource_type="mcp_tool",
                resource_id=uuid4(),
                before_summary={"arguments": {k: str(v)[:100] for k, v in arguments.items()}},
                after_summary={"is_error": is_error},
            )
        except Exception:
            pass

    def _execute_tool(self, name: str | None, arguments: dict[str, Any]) -> ToolCallResult:
        if not name:
            return ToolCallResult(
                content=[ToolCallContent(text="Missing required parameter: name")],
                isError=True,
            )

        if name == "query_service_status":
            software_identifier = arguments.get("software_identifier")
            if software_identifier not in ("CRM", "BUILD_CONSOLE"):
                return ToolCallResult(
                    content=[
                        ToolCallContent(
                            text=(
                                f"Unsupported software identifier: '{software_identifier}'. "
                                "Allowed: CRM, BUILD_CONSOLE."
                            )
                        )
                    ],
                    isError=True,
                )
            query = ServiceStatusQuery(software_identifier=software_identifier)
            res = self.status_tool.query(query)
            payload = {
                "software_identifier": res.software_identifier,
                "service_status": res.service_status.value,
                "availability": res.availability.value,
                "incident_summary": res.incident_summary,
                "checked_at": res.checked_at.isoformat(),
            }
            return ToolCallResult(
                content=[ToolCallContent(text=json.dumps(payload, ensure_ascii=False))],
                isError=False,
            )

        if name == "search_it_sop":
            query_str = arguments.get("query")
            if not query_str:
                return ToolCallResult(
                    content=[ToolCallContent(text="Missing 'query' in arguments.")],
                    isError=True,
                )
            limit = int(arguments.get("limit", 3))
            chunks = self.knowledge_service.retrieve_sops(query_str, limit=limit)
            search_payload = [c.model_dump(mode="json") for c in chunks]
            return ToolCallResult(
                content=[ToolCallContent(text=json.dumps(search_payload, ensure_ascii=False))],
                isError=False,
            )

        if name == "grounded_it_answer":
            query_str = arguments.get("query")
            if not query_str:
                return ToolCallResult(
                    content=[ToolCallContent(text="Missing 'query' in arguments.")],
                    isError=True,
                )
            ans = self.knowledge_service.generate_grounded_answer(query_str)
            ans_payload = ans.model_dump(mode="json")
            return ToolCallResult(
                content=[ToolCallContent(text=json.dumps(ans_payload, ensure_ascii=False))],
                isError=False,
            )

        return ToolCallResult(
            content=[ToolCallContent(text=f"Unknown tool: '{name}'")],
            isError=True,
        )
