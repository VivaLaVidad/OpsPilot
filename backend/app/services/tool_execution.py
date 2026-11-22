"""Transactional tool execution ledger and idempotency semantics."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import TypeAlias, cast
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.canonical_json import JSONValue, canonical_json_hash, normalize_json
from app.db.models.enums import ToolExecutionStatus
from app.db.models.workflow import ToolExecution
from app.repositories.tool_execution import ToolExecutionRepository
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.security.tenant import TenantContext
from app.services.exceptions import (
    ConcurrentExecutionUpdate,
    IdempotencyConflict,
    InvalidToolExecutionTransition,
    ToolExecutionNotFound,
    WorkflowExecutionNotFound,
)

FrozenJSONValue: TypeAlias = (
    None
    | bool
    | int
    | float
    | str
    | tuple["FrozenJSONValue", ...]
    | Mapping[str, "FrozenJSONValue"]
)
_TERMINAL_STATUSES = {
    ToolExecutionStatus.SUCCEEDED,
    ToolExecutionStatus.FAILED,
    ToolExecutionStatus.UNKNOWN,
}


@dataclass(frozen=True, slots=True)
class ToolExecutionReceipt:
    id: UUID
    execution_id: UUID
    tool_name: str
    idempotency_key: str
    request_hash: str
    status: ToolExecutionStatus
    result: Mapping[str, FrozenJSONValue] | None
    error_code: str | None
    created: bool


# Kept as a private compatibility alias for existing service-local callers/tests.
_normalize_json = normalize_json


def canonical_request_hash(
    *,
    execution_id: UUID,
    tool_name: str,
    parameters: Mapping[str, object],
    operation_version: str,
) -> str:
    """Hash the stable semantic request representation with SHA-256."""
    if not tool_name or not tool_name.strip():
        raise ValueError("tool_name must not be empty")
    if not operation_version or not operation_version.strip():
        raise ValueError("operation_version must not be empty")
    payload: dict[str, object] = {
        "execution_id": str(execution_id),
        "operation_version": operation_version,
        "parameters": parameters,
        "tool_name": tool_name,
    }
    return canonical_json_hash(payload)


def _freeze_json(value: JSONValue) -> FrozenJSONValue:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze_json(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_json(item) for item in value)
    return value


def _receipt(row: ToolExecution, *, created: bool) -> ToolExecutionReceipt:
    result: Mapping[str, FrozenJSONValue] | None = None
    if row.result is not None:
        normalized = _normalize_json(row.result)
        if not isinstance(normalized, dict):
            raise TypeError("Stored tool result must be a JSON object")
        result = cast(Mapping[str, FrozenJSONValue], _freeze_json(normalized))
    return ToolExecutionReceipt(
        id=row.id,
        execution_id=row.execution_id,
        tool_name=row.tool_name,
        idempotency_key=row.idempotency_key,
        request_hash=row.request_hash,
        status=row.status,
        result=result,
        error_code=row.error_code,
        created=created,
    )


class ToolExecutionService:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _ensure_transaction_boundary(self) -> None:
        if self._session.in_transaction():
            raise RuntimeError(
                "ToolExecutionService requires a Session without an active transaction"
            )

    def register_or_get(
        self,
        *,
        context: TenantContext,
        execution_id: UUID,
        tool_name: str,
        idempotency_key: str,
        parameters: Mapping[str, object],
        operation_version: str,
    ) -> ToolExecutionReceipt:
        if not idempotency_key or len(idempotency_key) > 255:
            raise ValueError("idempotency_key must contain 1 to 255 characters")
        if not tool_name or len(tool_name) > 160:
            raise ValueError("tool_name must contain 1 to 160 characters")
        request_hash = canonical_request_hash(
            execution_id=execution_id,
            tool_name=tool_name,
            parameters=parameters,
            operation_version=operation_version,
        )
        self._ensure_transaction_boundary()
        with self._session.begin():
            workflow_repository = WorkflowExecutionRepository(self._session, context.tenant_id)
            workflow = workflow_repository.get(execution_id)
            if workflow is None:
                raise WorkflowExecutionNotFound
            repository = ToolExecutionRepository(self._session, context.tenant_id)
            row: ToolExecution | None
            try:
                # The Service owns the savepoint and resolves only the declared idempotency
                # constraint. At READ COMMITTED, the scoped lookup observes the committed winner.
                with self._session.begin_nested():
                    row = repository.create(
                        workflow_execution=workflow,
                        tool_name=tool_name,
                        idempotency_key=idempotency_key,
                        request_hash=request_hash,
                    )
            except IntegrityError as error:
                if not repository.is_idempotency_constraint_violation(error):
                    raise
                row = repository.get_by_idempotency_key(
                    tool_name=tool_name, idempotency_key=idempotency_key
                )
                if row is None:
                    raise
                created = False
            else:
                created = True
            if row is None:
                raise RuntimeError("Tool execution insert returned no row")
            if row.request_hash != request_hash or row.execution_id != execution_id:
                raise IdempotencyConflict
            receipt = _receipt(row, created=created)
        return receipt

    def record_outcome(
        self,
        *,
        context: TenantContext,
        execution_id: UUID,
        tool_name: str,
        idempotency_key: str,
        status: ToolExecutionStatus,
        result: Mapping[str, object] | None = None,
        error_code: str | None = None,
    ) -> ToolExecutionReceipt:
        if status not in _TERMINAL_STATUSES:
            raise InvalidToolExecutionTransition("Outcome must be SUCCEEDED, FAILED, or UNKNOWN")
        normalized_result: dict[str, object] | None = None
        if result is not None:
            value = _normalize_json(result)
            if not isinstance(value, dict):
                raise TypeError("Tool result must be a JSON object")
            normalized_result = cast(dict[str, object], value)
        self._ensure_transaction_boundary()
        with self._session.begin():
            repository = ToolExecutionRepository(self._session, context.tenant_id)
            row = repository.get_by_idempotency_key_for_update(
                tool_name=tool_name, idempotency_key=idempotency_key
            )
            if row is None:
                raise ToolExecutionNotFound
            if row.execution_id != execution_id:
                raise IdempotencyConflict
            if row.status is not ToolExecutionStatus.STARTED:
                same_outcome = (
                    row.status is status
                    and _normalize_json(row.result) == normalized_result
                    and row.error_code == error_code
                )
                if same_outcome:
                    receipt = _receipt(row, created=False)
                else:
                    raise InvalidToolExecutionTransition(
                        f"Cannot change tool execution from {row.status.value} to {status.value}"
                    )
            else:
                updated = repository.update_outcome(
                    execution_record_id=row.id,
                    tool_name=tool_name,
                    idempotency_key=idempotency_key,
                    status=status,
                    result=normalized_result,
                    error_code=error_code,
                    finished_at=datetime.now(UTC),
                )
                if updated is None:
                    raise ConcurrentExecutionUpdate
                receipt = _receipt(updated, created=False)
        return receipt
