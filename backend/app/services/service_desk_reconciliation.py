"""Single-transaction controlled reconciliation service for stalled or interrupted requests."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from app.agent.tools.service_status import ServiceAvailability, ServiceStatusResult
from app.core.logging_context import get_request_id
from app.db.models.enums import ServiceDeskOutcome, ToolExecutionStatus, WorkflowExecutionStatus
from app.domain.workflow_lifecycle import WorkflowExecutionNotFound, validate_workflow_transition
from app.repositories.audit_log import AuditLogRepository
from app.repositories.service_desk_request import ServiceDeskRequestRepository
from app.repositories.tool_execution import ToolExecutionRepository
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.security.tenant import TenantContext
from app.services.exceptions import (
    ConcurrentExecutionUpdate,
    ReconciliationConflict,
    ReconciliationNotRequired,
)
from app.services.service_desk_result import ServiceDeskResultReceipt, _stored_receipt
from app.services.ticket_fallback import TicketFallbackService


class ServiceDeskReconciliationService:
    """Execute controlled human-in-the-loop / operator reconciliation in a single DB transaction."""

    def __init__(self, *, department_id: UUID | None) -> None:
        self._department_id = department_id

    def reconcile(
        self,
        *,
        session: Session,
        context: TenantContext,
        request_id: UUID,
        resolution: Literal["CONFIRM_TOOL_SUCCEEDED", "CONFIRM_TOOL_FAILED_AND_ESCALATE"],
        tool_result: ServiceStatusResult | None = None,
        error_code: str | None = None,
        comment: str | None = None,
        create_ticket: bool = True,
        correlation_id: str | None = None,
    ) -> ServiceDeskResultReceipt:
        """Resolve a NEEDS_RECONCILIATION request without automatically re-executing tools."""
        if session.in_transaction():
            raise RuntimeError("ServiceDeskReconciliationService requires a clean Session")
        if context.actor_id is None:
            raise WorkflowExecutionNotFound

        with session.begin():
            request_repo = ServiceDeskRequestRepository(session, context.tenant_id)
            request = request_repo.get(request_id)
            if request is None:
                raise WorkflowExecutionNotFound

            workflow_repo = WorkflowExecutionRepository(session, context.tenant_id)
            workflow = workflow_repo.get_for_update(request.workflow_execution_id)
            if workflow is None:
                raise WorkflowExecutionNotFound

            tool_repo = ToolExecutionRepository(session, context.tenant_id)
            tool = tool_repo.get_started_for_workflow_for_update(workflow.id)
            if tool is None:
                tool = tool_repo.get_by_idempotency_key_for_update(
                    tool_name="query_service_status",
                    idempotency_key=f"{workflow.id}:service-status:v1",
                )

            # Check if already reconciled or terminal (idempotent replay vs conflict)
            if request.outcome != ServiceDeskOutcome.NEEDS_RECONCILIATION.value:
                if request.outcome in {
                    ServiceDeskOutcome.ANSWERED.value,
                    ServiceDeskOutcome.TICKET_CREATED.value,
                    ServiceDeskOutcome.FAILED.value,
                }:
                    # Verify deep idempotency consistency against existing state
                    if resolution == "CONFIRM_TOOL_SUCCEEDED":
                        if tool_result is None:
                            raise ReconciliationConflict(
                                "Missing tool_result for SUCCEEDED resolution"
                            )
                        expected_outcome = (
                            ServiceDeskOutcome.ANSWERED.value
                            if tool_result.availability == ServiceAvailability.AVAILABLE
                            else ServiceDeskOutcome.TICKET_CREATED.value
                        )
                        if request.outcome != expected_outcome:
                            raise ReconciliationConflict(
                                f"Existing outcome {request.outcome} does not match "
                                f"{expected_outcome}"
                            )
                        if tool is not None:
                            if tool.status != ToolExecutionStatus.SUCCEEDED:
                                raise ReconciliationConflict(
                                    "Existing tool execution is not SUCCEEDED"
                                )
                            if tool.result is not None:
                                if (
                                    tool.result.get("software_identifier")
                                    != tool_result.software_identifier
                                ):
                                    raise ReconciliationConflict("Software identifier mismatch")
                                if (
                                    tool.result.get("availability")
                                    != tool_result.availability.value
                                ):
                                    raise ReconciliationConflict("Service availability mismatch")
                        return _stored_receipt(request, workflow.state)

                    if resolution == "CONFIRM_TOOL_FAILED_AND_ESCALATE":
                        selected_error = error_code or "TOOL_EXECUTION_FAILED"
                        expected_outcome = (
                            ServiceDeskOutcome.TICKET_CREATED.value
                            if create_ticket
                            else ServiceDeskOutcome.FAILED.value
                        )
                        if request.outcome != expected_outcome:
                            raise ReconciliationConflict(
                                f"Existing outcome {request.outcome} does not match "
                                f"{expected_outcome}"
                            )
                        if create_ticket and not request.ticket_id:
                            raise ReconciliationConflict("Ticket expected but not found on request")
                        if not create_ticket and request.ticket_id:
                            raise ReconciliationConflict("Unexpected ticket found on request")
                        if tool is not None:
                            if tool.status != ToolExecutionStatus.FAILED:
                                raise ReconciliationConflict(
                                    "Existing tool execution is not FAILED"
                                )
                            if tool.error_code is not None and tool.error_code != selected_error:
                                raise ReconciliationConflict(
                                    "Error code mismatch on tool execution"
                                )
                        return _stored_receipt(request, workflow.state)

                    raise ReconciliationConflict(
                        f"Request {request_id} has existing outcome {request.outcome}, "
                        f"which conflicts with resolution {resolution}"
                    )

                if request.outcome == ServiceDeskOutcome.PROCESSING.value:
                    raise ReconciliationNotRequired(
                        f"Request {request_id} is in PROCESSING; reconciliation is not required"
                    )

                raise ReconciliationConflict(
                    f"Request {request_id} has outcome {request.outcome}, cannot reconcile"
                )

            now = datetime.now(UTC)
            target_outcome: ServiceDeskOutcome
            target_state: WorkflowExecutionStatus
            target_response: str
            ticket_id: UUID | None = None
            target_error_code: str | None = None

            if resolution == "CONFIRM_TOOL_SUCCEEDED":
                if tool_result is None:
                    raise ValueError("tool_result is required for CONFIRM_TOOL_SUCCEEDED")

                if tool is not None and tool.status == ToolExecutionStatus.STARTED:
                    tool_repo.update_outcome(
                        execution_record_id=tool.id,
                        tool_name=tool.tool_name,
                        idempotency_key=tool.idempotency_key,
                        status=ToolExecutionStatus.SUCCEEDED,
                        result=tool_result.model_dump(mode="json"),
                        error_code=None,
                        finished_at=now,
                    )

                if tool_result.availability == ServiceAvailability.AVAILABLE:
                    target_outcome = ServiceDeskOutcome.ANSWERED
                    target_state = WorkflowExecutionStatus.SUCCEEDED
                    target_response = (
                        f"服务 {tool_result.software_identifier} 当前运行正常。已确认可正常使用。"
                    )
                else:
                    target_outcome = ServiceDeskOutcome.TICKET_CREATED
                    target_state = WorkflowExecutionStatus.WAITING_USER
                    ticket_receipt = TicketFallbackService(
                        session_factory=lambda: session,
                        department_id=self._department_id,
                    ).create_or_get_in_transaction(
                        session=session,
                        context=context,
                        service_desk_request_id=request.id,
                        category="software_access",
                        summary=(
                            f"{tool_result.software_identifier} "
                            f"服务异常（{tool_result.availability.value}）需要人工处理"
                        ),
                        diagnostic_summary=f"服务状态: {tool_result.availability.value}",
                    )
                    ticket_id = ticket_receipt.id
                    target_response = (
                        f"服务 {tool_result.software_identifier} "
                        f"状态为 {tool_result.availability.value}。"
                        f"已创建 IT 支持工单（{ticket_id}）。"
                    )

            elif resolution == "CONFIRM_TOOL_FAILED_AND_ESCALATE":
                selected_error = error_code or "TOOL_EXECUTION_FAILED"
                target_error_code = selected_error

                if tool is not None and tool.status == ToolExecutionStatus.STARTED:
                    tool_repo.update_outcome(
                        execution_record_id=tool.id,
                        tool_name=tool.tool_name,
                        idempotency_key=tool.idempotency_key,
                        status=ToolExecutionStatus.FAILED,
                        result=None,
                        error_code=selected_error,
                        finished_at=now,
                    )

                if create_ticket:
                    target_outcome = ServiceDeskOutcome.TICKET_CREATED
                    target_state = WorkflowExecutionStatus.WAITING_USER
                    ticket_receipt = TicketFallbackService(
                        session_factory=lambda: session,
                        department_id=self._department_id,
                    ).create_or_get_in_transaction(
                        session=session,
                        context=context,
                        service_desk_request_id=request.id,
                        category="software_access",
                        summary=f"工具执行异常升级工单（{selected_error}）",
                        diagnostic_summary=f"错误码: {selected_error}; 备注: {comment or '无'}",
                    )
                    ticket_id = ticket_receipt.id
                    target_response = (
                        f"工具执行失败（{selected_error}），已升级创建 IT 支持工单（{ticket_id}）。"
                    )
                else:
                    target_outcome = ServiceDeskOutcome.FAILED
                    target_state = WorkflowExecutionStatus.FAILED
                    ticket_id = None
                    target_response = f"工具执行失败（{selected_error}），请求已终止。"

            else:
                raise ValueError(f"Unsupported reconciliation resolution: {resolution}")

            validate_workflow_transition(workflow.state, target_state)
            updated_workflow = workflow_repo.transition(
                execution_id=workflow.id,
                expected_version=workflow.version,
                expected_state=workflow.state,
                target_state=target_state,
                error_code=target_error_code,
                ticket_id=ticket_id,
            )
            if updated_workflow is None:
                raise ConcurrentExecutionUpdate

            updated = request_repo.update_reconciled_result(
                request_id=request.id,
                outcome=target_outcome.value,
                result_text=target_response,
                ticket_id=ticket_id,
                completed_at=now,
            )
            if not updated:
                raise ConcurrentExecutionUpdate

            audit_repo = AuditLogRepository(session, context.tenant_id)
            active_corr_id = correlation_id or get_request_id() or f"reconcile-{request.id}"
            audit_repo.create(
                actor_id=context.actor_id,
                actor_snapshot=f"actor:{context.actor_id}",
                action="reconcile",
                resource_type="service_desk_request",
                resource_id=request.id,
                request_id=active_corr_id,
                before_summary={
                    "outcome": request.outcome,
                    "tool_status": tool.status.value if tool else None,
                    "workflow_version": workflow.version,
                },
                after_summary={
                    "resolution": resolution,
                    "outcome": target_outcome.value,
                    "ticket_id": str(ticket_id) if ticket_id else None,
                    "error_code": error_code,
                    "comment": comment[:200] if comment else None,
                },
            )

            receipt = ServiceDeskResultReceipt(
                request_id=request.id,
                workflow_execution_id=workflow.id,
                outcome=target_outcome,
                response=target_response,
                ticket_id=ticket_id,
                workflow_status=target_state,
                completed_at=now,
                persisted=True,
            )
        return receipt
