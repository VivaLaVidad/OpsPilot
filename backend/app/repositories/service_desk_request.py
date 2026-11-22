"""Tenant-scoped persistence for employee service desk requests."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.models.enums import UserStatus
from app.db.models.identity import User
from app.db.models.service_desk import ServiceDeskRequest
from app.db.models.workflow import WorkflowExecution
from app.domain.workflow_lifecycle import WorkflowExecutionNotFound, WorkflowRequesterInvalid


class ServiceDeskRequestRepository:
    """Read and create request records without owning Session transactions."""

    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self._session = session
        self._tenant_id = tenant_id

    def get(self, request_id: UUID) -> ServiceDeskRequest | None:
        statement = select(ServiceDeskRequest).where(
            ServiceDeskRequest.id == request_id,
            ServiceDeskRequest.tenant_id == self._tenant_id,
        )
        return self._session.scalar(statement)

    def get_by_workflow_execution_id(
        self, workflow_execution_id: UUID
    ) -> ServiceDeskRequest | None:
        statement = select(ServiceDeskRequest).where(
            ServiceDeskRequest.tenant_id == self._tenant_id,
            ServiceDeskRequest.workflow_execution_id == workflow_execution_id,
        )
        return self._session.scalar(statement)

    def list_recent(self, *, limit: int = 20) -> list[ServiceDeskRequest]:
        """Query recent requests within this tenant ordered by creation time descending."""
        statement = (
            select(ServiceDeskRequest)
            .where(ServiceDeskRequest.tenant_id == self._tenant_id)
            .order_by(ServiceDeskRequest.created_at.desc())
            .limit(min(max(limit, 1), 50))
        )
        return list(self._session.scalars(statement).all())

    def update_result(
        self,
        *,
        request_id: UUID,
        outcome: str,
        result_text: str,
        ticket_id: UUID | None,
        completed_at: datetime | None,
    ) -> bool:
        statement = (
            update(ServiceDeskRequest)
            .where(
                ServiceDeskRequest.id == request_id,
                ServiceDeskRequest.tenant_id == self._tenant_id,
                ServiceDeskRequest.outcome == "PROCESSING",
            )
            .values(
                outcome=outcome,
                result_text=result_text,
                ticket_id=ticket_id,
                completed_at=completed_at,
                updated_at=datetime.now(UTC),
            )
            .execution_options(synchronize_session=False)
        )
        return getattr(self._session.execute(statement), "rowcount", None) == 1

    def update_reconciled_result(
        self,
        *,
        request_id: UUID,
        outcome: str,
        result_text: str,
        ticket_id: UUID | None,
        completed_at: datetime | None,
    ) -> bool:
        statement = (
            update(ServiceDeskRequest)
            .where(
                ServiceDeskRequest.id == request_id,
                ServiceDeskRequest.tenant_id == self._tenant_id,
                ServiceDeskRequest.outcome.in_(["NEEDS_RECONCILIATION", "PROCESSING"]),
            )
            .values(
                outcome=outcome,
                result_text=result_text,
                ticket_id=ticket_id,
                completed_at=completed_at,
                updated_at=datetime.now(UTC),
            )
            .execution_options(synchronize_session=False)
        )
        return getattr(self._session.execute(statement), "rowcount", None) == 1

    def mark_needs_reconciliation(
        self,
        *,
        request_id: UUID,
        result_text: str = "执行已超时或中断，系统不会自动重跑；请由 IT 支持人员对账。",
    ) -> bool:
        statement = (
            update(ServiceDeskRequest)
            .where(
                ServiceDeskRequest.id == request_id,
                ServiceDeskRequest.tenant_id == self._tenant_id,
                ServiceDeskRequest.outcome == "PROCESSING",
            )
            .values(
                outcome="NEEDS_RECONCILIATION",
                result_text=result_text,
                completed_at=None,
                updated_at=datetime.now(UTC),
            )
            .execution_options(synchronize_session=False)
        )
        return getattr(self._session.execute(statement), "rowcount", None) == 1

    def create(
        self,
        *,
        requester_id: UUID,
        workflow_execution_id: UUID,
        submitted_text: str,
        request_hash: str,
        outcome: str | None = None,
        result_text: str | None = None,
    ) -> ServiceDeskRequest:
        requester_statement = (
            select(User.id)
            .where(
                User.id == requester_id,
                User.tenant_id == self._tenant_id,
                User.status == UserStatus.ACTIVE,
                User.deleted_at.is_(None),
            )
            .with_for_update()
        )
        if self._session.scalar(requester_statement) is None:
            raise WorkflowRequesterInvalid

        workflow_statement = (
            select(WorkflowExecution.id)
            .where(
                WorkflowExecution.id == workflow_execution_id,
                WorkflowExecution.tenant_id == self._tenant_id,
                WorkflowExecution.requester_id == requester_id,
            )
            .with_for_update()
        )
        if self._session.scalar(workflow_statement) is None:
            raise WorkflowExecutionNotFound

        row = ServiceDeskRequest(
            id=uuid4(),
            tenant_id=self._tenant_id,
            requester_id=requester_id,
            workflow_execution_id=workflow_execution_id,
            submitted_text=submitted_text,
            request_hash=request_hash,
            outcome=outcome,
            result_text=result_text,
        )
        self._session.add(row)
        self._session.flush()
        return row
