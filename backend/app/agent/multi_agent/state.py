"""Multi-Agent collaborative state definition for OpsPilot."""

from __future__ import annotations

from typing import Any, TypedDict
from uuid import UUID


class AgentAuditRecord(TypedDict):
    agent_name: str
    action: str
    timestamp: str
    details: dict[str, Any]


class MultiAgentState(TypedDict, total=False):
    request_id: UUID
    tenant_id: UUID
    user_message: str
    current_agent: str
    triage_result: dict[str, Any]
    diagnostic_result: dict[str, Any]
    action_result: dict[str, Any]
    audit_trail: list[dict[str, Any]]
    error: str | None
