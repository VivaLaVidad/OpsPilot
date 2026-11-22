"""Tenant-scoped queries for persisted workflow executions."""

from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models.enums import UserStatus, WorkflowExecutionStatus
from app.db.models.identity import User
from app.db.models.tickets import Ticket
from app.db.models.workflow import WorkflowExecution
from app.domain.workflow_lifecycle import (
    WorkflowExecutionNotFound,
    WorkflowRequesterInvalid,
    workflow_transition_increments_attempt,
)

IDEMPOTENCY_CONSTRAINT = "uq_workflow_tenant_idempotency"
_SQLITE_IDEMPOTENCY_COLUMNS = "workflow_executions.tenant_id, workflow_executions.idempotency_key"


def _is_idempotency_constraint_violation(error: IntegrityError) -> bool:
    diagnostic = getattr(error.orig, "diag", None)
    constraint_name = getattr(diagnostic, "constraint_name", None)
    if isinstance(constraint_name, str):
        return constraint_name == IDEMPOTENCY_CONSTRAINT
    return _SQLITE_IDEMPOTENCY_COLUMNS in str(error.orig)


class WorkflowExecutionRepository:
    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self._session = session
        self._tenant_id = tenant_id

    def get(self, execution_id: UUID) -> WorkflowExecution | None:
        statement = select(WorkflowExecution).where(
            WorkflowExecution.id == execution_id,
            WorkflowExecution.tenant_id == self._tenant_id,
        )
        return self._session.scalar(statement.execution_options(populate_existing=True))

    def get_for_update(self, execution_id: UUID) -> WorkflowExecution | None:
        statement = (
            select(WorkflowExecution)
            .where(
                WorkflowExecution.id == execution_id,
                WorkflowExecution.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        return self._session.scalar(statement.execution_options(populate_existing=True))

    def get_by_idempotency_key(self, idempotency_key: str) -> WorkflowExecution | None:
        statement = select(WorkflowExecution).where(
            WorkflowExecution.tenant_id == self._tenant_id,
            WorkflowExecution.idempotency_key == idempotency_key,
        )
        return self._session.scalar(statement.execution_options(populate_existing=True))

    def get_by_idempotency_key_for_update(self, idempotency_key: str) -> WorkflowExecution | None:
        statement = (
            select(WorkflowExecution)
            .where(
                WorkflowExecution.tenant_id == self._tenant_id,
                WorkflowExecution.idempotency_key == idempotency_key,
            )
            .with_for_update()
        )
        return self._session.scalar(statement.execution_options(populate_existing=True))

    def create(
        self,
        *,
        execution_id: UUID,
        requester_id: UUID,
        ticket_id: UUID | None,
        graph_thread_id: str,
        idempotency_key: str,
        request_hash: str,
    ) -> WorkflowExecution:
        self.validate_create_associations(requester_id=requester_id, ticket_id=ticket_id)
        row = WorkflowExecution(
            id=execution_id,
            tenant_id=self._tenant_id,
            requester_id=requester_id,
            ticket_id=ticket_id,
            graph_thread_id=graph_thread_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        self._session.add(row)
        self._session.flush()
        return row

    def validate_create_associations(self, *, requester_id: UUID, ticket_id: UUID | None) -> None:
        """Validate and lock tenant-owned associations for this transaction."""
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

        if ticket_id is not None:
            ticket_statement = (
                select(Ticket.id)
                .where(
                    Ticket.id == ticket_id,
                    Ticket.tenant_id == self._tenant_id,
                    Ticket.deleted_at.is_(None),
                )
                .with_for_update()
            )
            if self._session.scalar(ticket_statement) is None:
                raise WorkflowExecutionNotFound

    def transition(
        self,
        *,
        execution_id: UUID,
        expected_version: int,
        expected_state: WorkflowExecutionStatus,
        target_state: WorkflowExecutionStatus,
        error_code: str | None,
        ticket_id: UUID | None = None,
    ) -> WorkflowExecution | None:
        increment_attempt = workflow_transition_increments_attempt(expected_state, target_state)
        values: dict[str, object] = {
            "state": target_state,
            "version": WorkflowExecution.version + 1,
            "error_code": error_code,
        }
        if ticket_id is not None:
            values["ticket_id"] = ticket_id
        if increment_attempt:
            values["attempt"] = WorkflowExecution.attempt + 1
        statement = (
            update(WorkflowExecution)
            .where(
                WorkflowExecution.id == execution_id,
                WorkflowExecution.tenant_id == self._tenant_id,
                WorkflowExecution.version == expected_version,
                WorkflowExecution.state == expected_state,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        result = self._session.execute(statement)
        if getattr(result, "rowcount", None) != 1:
            return None
        refreshed = select(WorkflowExecution).where(
            WorkflowExecution.id == execution_id,
            WorkflowExecution.tenant_id == self._tenant_id,
        )
        return self._session.scalar(refreshed.execution_options(populate_existing=True))

    @staticmethod
    def is_idempotency_constraint_violation(error: IntegrityError) -> bool:
        return _is_idempotency_constraint_violation(error)
