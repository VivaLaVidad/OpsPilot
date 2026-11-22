"""Tenant-aware WorkflowExecution creation, idempotency, and lifecycle rules."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.canonical_json import canonical_json_hash
from app.db.models.enums import WorkflowExecutionStatus
from app.db.models.workflow import WorkflowExecution
from app.domain.workflow_lifecycle import (
    validate_workflow_transition,
)
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.security.tenant import TenantContext
from app.services.exceptions import (
    ConcurrentExecutionUpdate,
    IdempotencyConflict,
    WorkflowExecutionNotFound,
    WorkflowRequesterInvalid,
)

_IDEMPOTENCY_SCHEMA_VERSION = "workflow-request-v1"


@dataclass(frozen=True, slots=True)
class WorkflowExecutionReceipt:
    id: UUID
    tenant_id: UUID
    requester_id: UUID
    ticket_id: UUID | None
    graph_thread_id: str
    state: WorkflowExecutionStatus
    attempt: int
    version: int
    error_code: str | None
    idempotency_key: str
    request_hash: str
    created: bool


def _receipt(row: WorkflowExecution, *, created: bool) -> WorkflowExecutionReceipt:
    return WorkflowExecutionReceipt(
        id=row.id,
        tenant_id=row.tenant_id,
        requester_id=row.requester_id,
        ticket_id=row.ticket_id,
        graph_thread_id=row.graph_thread_id,
        state=row.state,
        attempt=row.attempt,
        version=row.version,
        error_code=row.error_code,
        idempotency_key=row.idempotency_key,
        request_hash=row.request_hash,
        created=created,
    )


class WorkflowExecutionService:
    """Owns workflow business transactions; repositories never commit or roll back."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def _ensure_transaction_boundary(self) -> None:
        if self._session.in_transaction():
            raise RuntimeError(
                "WorkflowExecutionService requires a Session without an active transaction"
            )

    def create_or_get(
        self,
        *,
        context: TenantContext,
        idempotency_key: str,
        workflow_type: str,
        request_data: Mapping[str, object],
        ticket_id: UUID | None = None,
        workflow_version: str = "v1",
    ) -> WorkflowExecutionReceipt:
        self._ensure_transaction_boundary()
        with self._session.begin():
            receipt = self.create_or_get_in_transaction(
                context=context,
                idempotency_key=idempotency_key,
                workflow_type=workflow_type,
                request_data=request_data,
                ticket_id=ticket_id,
                workflow_version=workflow_version,
            )
        return receipt

    def create_or_get_in_transaction(
        self,
        *,
        context: TenantContext,
        idempotency_key: str,
        workflow_type: str,
        request_data: Mapping[str, object],
        ticket_id: UUID | None = None,
        workflow_version: str = "v1",
    ) -> WorkflowExecutionReceipt:
        """Create or retrieve a workflow inside a caller-owned transaction.

        This method never starts, commits, rolls back, or closes the Session.
        The caller must have an active transaction and own its complete boundary.
        """
        if not idempotency_key or len(idempotency_key) > 255:
            raise ValueError("idempotency_key must contain 1 to 255 characters")
        if not workflow_type or len(workflow_type) > 160:
            raise ValueError("workflow_type must contain 1 to 160 characters")
        if not workflow_version or len(workflow_version) > 100:
            raise ValueError("workflow_version must contain 1 to 100 characters")
        actor_id = context.actor_id
        if actor_id is None:
            raise WorkflowRequesterInvalid

        request_hash = canonical_json_hash(
            {
                "request_data": request_data,
                "requester_id": str(actor_id),
                "schema_version": _IDEMPOTENCY_SCHEMA_VERSION,
                "ticket_id": str(ticket_id) if ticket_id else None,
                "workflow_type": workflow_type,
                "workflow_version": workflow_version,
            }
        )
        if not self._session.in_transaction():
            raise RuntimeError("create_or_get_in_transaction requires an active transaction")

        repository = WorkflowExecutionRepository(self._session, context.tenant_id)
        repository.validate_create_associations(requester_id=actor_id, ticket_id=ticket_id)
        existing = repository.get_by_idempotency_key(idempotency_key)
        if existing is not None:
            if existing.requester_id != actor_id:
                raise WorkflowExecutionNotFound
            if existing.request_hash != request_hash:
                raise IdempotencyConflict
            return _receipt(existing, created=False)

        try:
            with self._session.begin_nested():
                row = repository.create(
                    execution_id=uuid4(),
                    requester_id=actor_id,
                    ticket_id=ticket_id,
                    graph_thread_id=f"ops-{uuid4()}",
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                )
        except IntegrityError as error:
            if not repository.is_idempotency_constraint_violation(error):
                raise
            winner = repository.get_by_idempotency_key(idempotency_key)
            if winner is None:
                raise
            if winner.requester_id != actor_id:
                raise WorkflowExecutionNotFound from None
            if winner.request_hash != request_hash:
                raise IdempotencyConflict from None
            return _receipt(winner, created=False)
        return _receipt(row, created=True)

    def get(self, *, context: TenantContext, execution_id: UUID) -> WorkflowExecutionReceipt:
        self._ensure_transaction_boundary()
        with self._session.begin():
            row = WorkflowExecutionRepository(self._session, context.tenant_id).get(execution_id)
            if row is None:
                raise WorkflowExecutionNotFound
            receipt = _receipt(row, created=False)
        return receipt

    def transition(
        self,
        *,
        context: TenantContext,
        execution_id: UUID,
        target: WorkflowExecutionStatus,
        expected_version: int,
        error_code: str | None = None,
    ) -> WorkflowExecutionReceipt:
        self._ensure_transaction_boundary()
        with self._session.begin():
            repository = WorkflowExecutionRepository(self._session, context.tenant_id)
            row = repository.get_for_update(execution_id)
            if row is None:
                raise WorkflowExecutionNotFound
            if row.version != expected_version:
                raise ConcurrentExecutionUpdate
            validate_workflow_transition(row.state, target)
            updated = repository.transition(
                execution_id=execution_id,
                expected_version=expected_version,
                expected_state=row.state,
                target_state=target,
                error_code=error_code,
            )
            if updated is None:
                raise ConcurrentExecutionUpdate
            receipt = _receipt(updated, created=False)
        return receipt
