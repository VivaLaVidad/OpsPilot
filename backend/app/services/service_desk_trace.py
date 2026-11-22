"""Execution trace aggregation service for service-desk requests."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from app.api.schemas.service_desk import (
    AuditLogTraceItem,
    ExecutionTraceResponse,
    ServiceDeskRequestTraceItem,
    TicketTraceItem,
    ToolExecutionTraceItem,
    WorkflowExecutionTraceItem,
)
from app.db.models.enums import ServiceDeskOutcome
from app.domain.workflow_lifecycle import WorkflowExecutionNotFound
from app.repositories.audit_log import AuditLogRepository
from app.repositories.service_desk_request import ServiceDeskRequestRepository
from app.repositories.ticket import TicketRepository
from app.repositories.tool_execution import ToolExecutionRepository
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.security.tenant import TenantContext


class ServiceDeskTraceService:
    """Read the complete persisted execution trace with strict tenant isolation."""

    def get_trace(
        self,
        *,
        session: Session,
        context: TenantContext,
        request_id: UUID,
    ) -> ExecutionTraceResponse:
        """Fetch request, workflow, tool execution ledger, ticket, and audit records."""
        if context.actor_id is None:
            raise WorkflowExecutionNotFound

        request = ServiceDeskRequestRepository(session, context.tenant_id).get(request_id)
        if request is None:
            raise WorkflowExecutionNotFound

        workflow = WorkflowExecutionRepository(session, context.tenant_id).get(
            request.workflow_execution_id
        )
        if workflow is None:
            raise WorkflowExecutionNotFound

        tool_rows = ToolExecutionRepository(session, context.tenant_id).list_by_execution(
            workflow.id
        )
        tool_items: list[ToolExecutionTraceItem] = [
            ToolExecutionTraceItem(
                id=tool.id,
                tool_name=tool.tool_name,
                idempotency_key=tool.idempotency_key,
                status=tool.status,
                result=tool.result,
                error_code=tool.error_code,
                started_at=tool.started_at,
                finished_at=tool.finished_at,
            )
            for tool in tool_rows
        ]

        ticket_item: TicketTraceItem | None = None
        if request.ticket_id is not None:
            ticket_row = TicketRepository(session, context.tenant_id).get(request.ticket_id)
            if ticket_row is not None:
                ticket_item = TicketTraceItem(
                    id=ticket_row.id,
                    status=ticket_row.status,
                    priority=ticket_row.priority,
                    category=ticket_row.category,
                    summary=ticket_row.summary,
                    created_at=ticket_row.created_at,
                )

        audit_repo = AuditLogRepository(session, context.tenant_id)
        audit_logs = audit_repo.list_by_resource(
            resource_type="service_desk_request", resource_id=request.id
        )
        merged_logs = [
            AuditLogTraceItem(
                id=log.id,
                action=log.action,
                resource_type=log.resource_type,
                resource_id=log.resource_id,
                actor_id=log.actor_id,
                actor_snapshot=log.actor_snapshot,
                request_id=log.request_id,
                before_summary=log.before_summary,
                after_summary=log.after_summary,
                created_at=log.created_at,
            )
            for log in sorted(audit_logs, key=lambda entry: entry.created_at)
        ]

        request_item = ServiceDeskRequestTraceItem(
            id=request.id,
            requester_id=request.requester_id,
            outcome=ServiceDeskOutcome(request.outcome) if request.outcome else None,
            result_text=request.result_text,
            ticket_id=request.ticket_id,
            submitted_text_preview=request.submitted_text[:120],
            created_at=request.created_at,
            completed_at=request.completed_at,
        )

        workflow_item = WorkflowExecutionTraceItem(
            id=workflow.id,
            state=workflow.state,
            current_node=workflow.current_node,
            attempt=workflow.attempt,
            version=workflow.version,
            graph_thread_id=workflow.graph_thread_id,
            error_code=workflow.error_code,
            lease_until=workflow.lease_until,
        )

        return ExecutionTraceResponse(
            request=request_item,
            workflow=workflow_item,
            tool_executions=tool_items,
            ticket=ticket_item,
            audit_logs=merged_logs,
        )
