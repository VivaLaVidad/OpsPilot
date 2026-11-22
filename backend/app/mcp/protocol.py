"""JSON-RPC 2.0 and Model Context Protocol (MCP) data models."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class JSONRPCError(BaseModel):
    code: int
    message: str
    data: Any | None = None


class JSONRPCRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: str | int | None = None
    method: str
    params: dict[str, Any] | None = None


class JSONRPCResponse(BaseModel):
    jsonrpc: str = "2.0"
    id: str | int | None = None
    result: Any | None = None
    error: JSONRPCError | None = None


class Implementation(BaseModel):
    name: str = "opspilot-mcp-server"
    version: str = "1.0.0"


class ServerCapabilities(BaseModel):
    tools: dict[str, bool] = Field(default_factory=lambda: {"listChanged": False})
    resources: dict[str, bool] = Field(
        default_factory=lambda: {"subscribe": False, "listChanged": False}
    )


class InitializeResult(BaseModel):
    protocolVersion: str = "2024-11-05"
    capabilities: ServerCapabilities = Field(default_factory=ServerCapabilities)
    serverInfo: Implementation = Field(default_factory=Implementation)


class ToolDefinition(BaseModel):
    name: str
    description: str
    inputSchema: dict[str, Any]


class ToolListResult(BaseModel):
    tools: list[ToolDefinition]


class ToolCallContent(BaseModel):
    type: str = "text"
    text: str


class ToolCallResult(BaseModel):
    content: list[ToolCallContent]
    isError: bool = False
