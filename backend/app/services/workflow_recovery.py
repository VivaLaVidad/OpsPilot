"""Detection and safe CAS escalation of stalled or timed-out workflow executions."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging_context import get_request_id
from app.db.models.enums import ToolExecutionStatus, WorkflowExecutionStatus
from app.db.models.service_desk import ServiceDeskRequest
from app.db.models.workflow import ToolExecution, WorkflowExecution
from app.repositories.audit_log import AuditLogRepository
from app.repositories.service_desk_request import ServiceDeskRequestRepository
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.security.tenant import TenantContext


class _CasIntervention(Exception):
    """Internal sentinel indicating a concurrent transaction modified the execution."""


class WorkflowRecoveryService:
    """Scan and safely escalate stale in-progress executions to NEEDS_RECONCILIATION."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] | Callable[[], Session],
    ) -> None:
        self._session_factory = session_factory

    def escalate_stale_executions(
        self,
        *,
        context: TenantContext,
        stale_after_seconds: int = 300,
        clock: Callable[[], datetime] | None = None,
    ) -> list[UUID]:
        """Detect stalled/interrupted executions and mark them NEEDS_RECONCILIATION via CAS."""
        now = clock() if clock is not None else datetime.now(UTC)
        cutoff = now - timedelta(seconds=stale_after_seconds)

        escalated_ids: list[UUID] = []

        # 1. Discover candidates in the caller's tenant
        with self._session_factory() as scan_session:
            # Query candidate requests that are still PROCESSING
            tool_stale_subq = (
                select(ToolExecution.execution_id)
                .where(
                    ToolExecution.tenant_id == context.tenant_id,
                    ToolExecution.status == ToolExecutionStatus.STARTED,
                    ToolExecution.started_at <= cutoff,
                )
                .scalar_subquery()
            )

            statement = (
                select(ServiceDeskRequest.id)
                .join(
                    WorkflowExecution,
                    WorkflowExecution.id == ServiceDeskRequest.workflow_execution_id,
                )
                .where(
                    ServiceDeskRequest.tenant_id == context.tenant_id,
                    ServiceDeskRequest.outcome == "PROCESSING",
                    WorkflowExecution.tenant_id == context.tenant_id,
                    WorkflowExecution.state == WorkflowExecutionStatus.RUNNING,
                    or_(
                        WorkflowExecution.updated_at <= cutoff,
                        (
                            WorkflowExecution.lease_until.is_not(None)
                            & (WorkflowExecution.lease_until <= now)
                        ),
                        WorkflowExecution.id.in_(tool_stale_subq),
                    ),
                )
            )
            candidate_ids = list(scan_session.scalars(statement).all())

        # 2. Process each candidate under optimistic CAS lock
        for candidate_id in candidate_ids:
            with self._session_factory() as session:
                try:
                    with session.begin():
                        request_repo = ServiceDeskRequestRepository(session, context.tenant_id)
                        request = request_repo.get(candidate_id)
                        if request is None or request.outcome != "PROCESSING":
                            continue

                        workflow_repo = WorkflowExecutionRepository(session, context.tenant_id)
                        workflow = workflow_repo.get_for_update(request.workflow_execution_id)
                        if workflow is None or workflow.state != WorkflowExecutionStatus.RUNNING:
                            continue

                        # Mark request NEEDS_RECONCILIATION
                        marked = request_repo.mark_needs_reconciliation(
                            request_id=request.id,
                            result_text=(
                                "执行已超时或中断，系统不会自动重跑；请由 IT 支持人员对账。"
                            ),
                        )
                        if not marked:
                            continue

                        # CAS version bump and record error_code on WorkflowExecution
                        workflow_stmt = (
                            update(WorkflowExecution)
                            .where(
                                WorkflowExecution.id == workflow.id,
                                WorkflowExecution.tenant_id == context.tenant_id,
                                WorkflowExecution.version == workflow.version,
                                WorkflowExecution.state == WorkflowExecutionStatus.RUNNING,
                            )
                            .values(
                                version=WorkflowExecution.version + 1,
                                error_code="EXECUTION_STALE_NEEDS_RECONCILIATION",
                                updated_at=now,
                            )
                            .execution_options(synchronize_session=False)
                        )
                        result = session.execute(workflow_stmt)
                        if getattr(result, "rowcount", None) != 1:
                            raise _CasIntervention

                        audit_repo = AuditLogRepository(session, context.tenant_id)
                        correlation_id = get_request_id() or f"recovery-{candidate_id}"
                        audit_repo.create(
                            actor_id=context.actor_id,
                            actor_snapshot=f"system:recovery:{context.actor_id}",
                            action="workflow.stale_escalated",
                            resource_type="service_desk_request",
                            resource_id=request.id,
                            request_id=correlation_id,
                            before_summary={
                                "outcome": "PROCESSING",
                                "workflow_version": workflow.version,
                            },
                            after_summary={
                                "outcome": "NEEDS_RECONCILIATION",
                                "error_code": "EXECUTION_STALE_NEEDS_RECONCILIATION",
                            },
                        )
                        escalated_ids.append(candidate_id)
                except _CasIntervention:
                    continue
                except Exception:
                    # Skip candidate on unexpected lock/transaction error
                    continue

        return escalated_ids
