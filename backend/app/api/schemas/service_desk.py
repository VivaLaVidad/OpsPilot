"""Public request and response contracts for the service-desk API."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from app.agent.tools.service_status import ServiceStatusResult
from app.db.models.enums import (
    ServiceDeskOutcome,
    TicketPriority,
    TicketStatus,
    ToolExecutionStatus,
    WorkflowExecutionStatus,
)
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ServiceDeskRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    message: str = Field(min_length=1, max_length=4000)

    @field_validator("message")
    @classmethod
    def require_non_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


class ServiceDeskRequestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: UUID
    workflow_execution_id: UUID
    outcome: ServiceDeskOutcome
    response: str
    ticket_id: UUID | None
    workflow_status: WorkflowExecutionStatus
    completed_at: datetime | None


class ServiceDeskReconcileRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution: Literal["CONFIRM_TOOL_SUCCEEDED", "CONFIRM_TOOL_FAILED_AND_ESCALATE"]
    tool_result: ServiceStatusResult | None = None
    error_code: str | None = Field(default=None, max_length=100)
    comment: str | None = Field(default=None, max_length=1000)
    create_ticket: bool = True

    @model_validator(mode="after")
    def validate_resolution_requirements(self) -> "ServiceDeskReconcileRequestBody":
        if self.resolution == "CONFIRM_TOOL_SUCCEEDED" and self.tool_result is None:
            raise ValueError("tool_result is required when resolution is CONFIRM_TOOL_SUCCEEDED")
        return self


class ServiceDeskRequestListItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    workflow_execution_id: UUID
    requester_id: UUID
    outcome: ServiceDeskOutcome | None
    result_text: str | None
    ticket_id: UUID | None
    submitted_text_preview: str
    created_at: datetime
    completed_at: datetime | None


class RuntimeInfoResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    app_env: str
    llm_provider: str
    llm_model: str | None
    llm_response_mode: str
    database_dialect: str
    allowlisted_tools: list[str]


class ToolExecutionTraceItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    tool_name: str
    idempotency_key: str
    status: ToolExecutionStatus
    result: dict[str, Any] | None
    error_code: str | None
    started_at: datetime
    finished_at: datetime | None


class WorkflowExecutionTraceItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    state: WorkflowExecutionStatus
    current_node: str | None
    attempt: int
    version: int
    graph_thread_id: str
    error_code: str | None
    lease_until: datetime | None


class TicketTraceItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    status: TicketStatus
    priority: TicketPriority
    category: str
    summary: str
    created_at: datetime


class AuditLogTraceItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    action: str
    resource_type: str
    resource_id: UUID
    actor_id: UUID | None
    actor_snapshot: str | None
    request_id: str | None
    before_summary: dict[str, Any] | None
    after_summary: dict[str, Any] | None
    created_at: datetime


class ServiceDeskRequestTraceItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    requester_id: UUID
    outcome: ServiceDeskOutcome | None
    result_text: str | None
    ticket_id: UUID | None
    submitted_text_preview: str
    created_at: datetime
    completed_at: datetime | None


class ExecutionTraceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    request: ServiceDeskRequestTraceItem
    workflow: WorkflowExecutionTraceItem
    tool_executions: list[ToolExecutionTraceItem]
    ticket: TicketTraceItem | None
    audit_logs: list[AuditLogTraceItem]
