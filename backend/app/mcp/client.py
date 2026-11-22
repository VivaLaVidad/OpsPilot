"""MCP Client implementation for communicating with OpsPilot MCP Server."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from app.mcp.protocol import (
    InitializeResult,
    JSONRPCRequest,
    ToolCallResult,
    ToolDefinition,
    ToolListResult,
)
from app.mcp.server import OpsPilotMCPServer


class LocalMCPClient:
    """In-process MCP Client interfacing directly with OpsPilotMCPServer."""

    def __init__(self, server: OpsPilotMCPServer) -> None:
        self.server = server

    def initialize(self) -> InitializeResult:
        req = JSONRPCRequest(id=str(uuid4()), method="initialize")
        resp = self.server.handle_request(req)
        if resp.error:
            raise RuntimeError(f"MCP Initialize failed: {resp.error.message}")
        return InitializeResult.model_validate(resp.result)

    def ping(self) -> bool:
        req = JSONRPCRequest(id=str(uuid4()), method="ping")
        resp = self.server.handle_request(req)
        return resp.error is None

    def list_tools(self) -> list[ToolDefinition]:
        req = JSONRPCRequest(id=str(uuid4()), method="tools/list")
        resp = self.server.handle_request(req)
        if resp.error:
            raise RuntimeError(f"MCP list_tools failed: {resp.error.message}")
        result = ToolListResult.model_validate(resp.result)
        return result.tools

    def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolCallResult:
        req = JSONRPCRequest(
            id=str(uuid4()),
            method="tools/call",
            params={"name": name, "arguments": arguments},
        )
        resp = self.server.handle_request(req)
        if resp.error:
            raise RuntimeError(f"MCP call_tool '{name}' failed: {resp.error.message}")
        return ToolCallResult.model_validate(resp.result)
