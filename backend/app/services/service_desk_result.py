"""Atomically finalize service-desk business results and read safe tenant-scoped status."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.db.models.enums import ServiceDeskOutcome, ToolExecutionStatus, WorkflowExecutionStatus
from app.db.models.service_desk import ServiceDeskRequest
from app.db.models.workflow import WorkflowExecution
from app.domain.workflow_lifecycle import validate_workflow_transition
from app.repositories.service_desk_request import ServiceDeskRequestRepository
from app.repositories.ticket import TicketAssociationInvalid
from app.repositories.tool_execution import ToolExecutionRepository
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.security.tenant import TenantContext
from app.services.exceptions import (
    ConcurrentExecutionUpdate,
    WorkflowExecutionNotFound,
)
from app.services.ticket_fallback import (
    ServiceDeskRequestUnavailable,
    TicketDepartmentUnavailable,
    TicketFallbackReceipt,
    TicketFallbackService,
)


class ServiceDeskResultUnavailable(Exception):
    """A terminal workflow exists but has no durable business response."""


@dataclass(frozen=True, slots=True)
class ServiceDeskResultReceipt:
    request_id: UUID
    workflow_execution_id: UUID
    outcome: ServiceDeskOutcome
    response: str
    ticket_id: UUID | None
    workflow_status: WorkflowExecutionStatus
    completed_at: datetime | None
    persisted: bool


def _stored_receipt(
    request: ServiceDeskRequest, workflow_status: WorkflowExecutionStatus
) -> ServiceDeskResultReceipt:
    if request.outcome is None or request.result_text is None:
        raise ServiceDeskResultUnavailable
    completed_at = request.completed_at
    if completed_at is not None and completed_at.tzinfo is None:
        completed_at = completed_at.replace(tzinfo=UTC)
    return ServiceDeskResultReceipt(
        request_id=request.id,
        workflow_execution_id=request.workflow_execution_id,
        outcome=ServiceDeskOutcome(request.outcome),
        response=request.result_text,
        ticket_id=request.ticket_id,
        workflow_status=workflow_status,
        completed_at=completed_at,
        persisted=True,
    )


class ServiceDeskCompletionService:
    """Own the short transaction that writes ticket, workflow state and final response."""

    def __init__(self, *, department_id: UUID | None) -> None:
        self._department_id = department_id

    def finalize(
        self,
        *,
        session: Session,
        context: TenantContext,
        request_id: UUID,
        expected_workflow_version: int,
        outcome: ServiceDeskOutcome,
        response: str,
        ticket_required: bool = False,
        ticket_category: str = "software_access",
        ticket_summary: str = "IT 软件访问问题需要人工处理",
        ticket_diagnostic_summary: str | None = None,
        error_code: str | None = None,
    ) -> ServiceDeskResultReceipt:
        if session.in_transaction():
            raise RuntimeError("ServiceDeskCompletionService requires a clean Session")
        if not response.strip() or len(response) > 8000:
            raise ValueError("response must contain 1 to 8000 characters")
        if context.actor_id is None:
            raise WorkflowExecutionNotFound

        with session.begin():
            request_repository = ServiceDeskRequestRepository(session, context.tenant_id)
            request = request_repository.get(request_id)
            if request is None or request.requester_id != context.actor_id:
                raise WorkflowExecutionNotFound
            workflow_repository = WorkflowExecutionRepository(session, context.tenant_id)
            workflow = workflow_repository.get_for_update(request.workflow_execution_id)
            if workflow is None or workflow.requester_id != context.actor_id:
                raise WorkflowExecutionNotFound
            if request.outcome != ServiceDeskOutcome.PROCESSING.value:
                receipt = _stored_receipt(request, workflow.state)
            else:
                if (
                    workflow.state is not WorkflowExecutionStatus.RUNNING
                    or workflow.version != expected_workflow_version
                ):
                    raise ConcurrentExecutionUpdate

                ticket_receipt: TicketFallbackReceipt | None = None
                selected_outcome = outcome
                selected_response = response
                selected_error_code = error_code
                target_state: WorkflowExecutionStatus | None

                if outcome in {
                    ServiceDeskOutcome.PROCESSING,
                    ServiceDeskOutcome.NEEDS_RECONCILIATION,
                }:
                    target_state = None
                elif ticket_required:
                    try:
                        ticket_receipt = TicketFallbackService(
                            session_factory=lambda: session,
                            department_id=self._department_id,
                        ).create_or_get_in_transaction(
                            session=session,
                            context=context,
                            service_desk_request_id=request.id,
                            category=ticket_category,
                            summary=ticket_summary,
                            diagnostic_summary=ticket_diagnostic_summary,
                        )
                    except (
                        TicketAssociationInvalid,
                        TicketDepartmentUnavailable,
                        ServiceDeskRequestUnavailable,
                    ):
                        selected_outcome = ServiceDeskOutcome.FAILED
                        selected_response = "当前无法安全路由到 IT 支持部门，请联系管理员处理。"
                        selected_error_code = "TICKET_ROUTING_UNAVAILABLE"
                        target_state = WorkflowExecutionStatus.FAILED
                    else:
                        selected_outcome = ServiceDeskOutcome.TICKET_CREATED
                        selected_response = (
                            f"{response.rstrip()} 已创建 IT 支持工单（{ticket_receipt.id}）。"
                        )
                        target_state = WorkflowExecutionStatus.WAITING_USER
                else:
                    target_state = {
                        ServiceDeskOutcome.ANSWERED: WorkflowExecutionStatus.SUCCEEDED,
                        ServiceDeskOutcome.NEEDS_CLARIFICATION: (
                            WorkflowExecutionStatus.WAITING_USER
                        ),
                        ServiceDeskOutcome.FAILED: WorkflowExecutionStatus.FAILED,
                    }.get(outcome)
                    if target_state is None:
                        raise ValueError("Unsupported service-desk terminal outcome")

                ticket_id = ticket_receipt.id if ticket_receipt is not None else None
                final_workflow: WorkflowExecution = workflow
                if target_state is None:
                    persisted_completed_at = None
                else:
                    validate_workflow_transition(workflow.state, target_state)
                    updated_workflow = workflow_repository.transition(
                        execution_id=workflow.id,
                        expected_version=expected_workflow_version,
                        expected_state=workflow.state,
                        target_state=target_state,
                        error_code=(
                            selected_error_code
                            if target_state is WorkflowExecutionStatus.FAILED
                            else None
                        ),
                        ticket_id=ticket_id,
                    )
                    if updated_workflow is None:
                        raise ConcurrentExecutionUpdate
                    final_workflow = updated_workflow
                    persisted_completed_at = datetime.now(UTC)

                saved = request_repository.update_result(
                    request_id=request.id,
                    outcome=selected_outcome.value,
                    result_text=selected_response,
                    ticket_id=ticket_id,
                    completed_at=persisted_completed_at,
                )
                if not saved:
                    raise ConcurrentExecutionUpdate
                receipt = ServiceDeskResultReceipt(
                    request_id=request.id,
                    workflow_execution_id=workflow.id,
                    outcome=selected_outcome,
                    response=selected_response,
                    ticket_id=ticket_id,
                    workflow_status=final_workflow.state,
                    completed_at=persisted_completed_at,
                    persisted=True,
                )
        return receipt


class ServiceDeskQueryService:
    """Read request outcome and derive safe in-progress/reconciliation status."""

    def get(
        self, *, session: Session, context: TenantContext, request_id: UUID
    ) -> ServiceDeskResultReceipt:
        if session.in_transaction():
            raise RuntimeError("ServiceDeskQueryService requires a clean Session")
        if context.actor_id is None:
            raise WorkflowExecutionNotFound
        with session.begin():
            request = ServiceDeskRequestRepository(session, context.tenant_id).get(request_id)
            if request is None or request.requester_id != context.actor_id:
                raise WorkflowExecutionNotFound
            workflow = WorkflowExecutionRepository(session, context.tenant_id).get(
                request.workflow_execution_id
            )
            if workflow is None:
                raise WorkflowExecutionNotFound
            if request.outcome not in {
                None,
                ServiceDeskOutcome.PROCESSING.value,
            }:
                receipt = _stored_receipt(request, workflow.state)
            elif workflow.state in {
                WorkflowExecutionStatus.QUEUED,
                WorkflowExecutionStatus.RUNNING,
            }:
                outcome = ServiceDeskOutcome.PROCESSING
                response = "请求正在处理中，请稍后查询。"
                if workflow.state is WorkflowExecutionStatus.RUNNING:
                    tool = ToolExecutionRepository(
                        session, context.tenant_id
                    ).get_for_workflow_and_key(
                        execution_id=workflow.id,
                        tool_name="query_service_status",
                        idempotency_key=f"{workflow.id}:service-status:v1",
                    )
                    if tool is not None and tool.status is ToolExecutionStatus.STARTED:
                        outcome = ServiceDeskOutcome.NEEDS_RECONCILIATION
                        response = (
                            "工具执行结果暂时无法确认，系统不会自动重跑；请由 IT 支持人员对账。"
                        )
                receipt = ServiceDeskResultReceipt(
                    request_id=request.id,
                    workflow_execution_id=workflow.id,
                    outcome=outcome,
                    response=(
                        request.result_text
                        if outcome is ServiceDeskOutcome.PROCESSING and request.result_text
                        else response
                    ),
                    ticket_id=None,
                    workflow_status=workflow.state,
                    completed_at=None,
                    persisted=False,
                )
            else:
                raise ServiceDeskResultUnavailable
        return receipt
