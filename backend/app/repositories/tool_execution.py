"""Tenant-scoped persistence operations for tool execution ledger rows."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models.enums import ToolExecutionStatus
from app.db.models.workflow import ToolExecution, WorkflowExecution

IDEMPOTENCY_CONSTRAINT = "uq_tool_executions_tenant_tool_idempotency"
_SQLITE_IDEMPOTENCY_COLUMNS = (
    "tool_executions.tenant_id, tool_executions.tool_name, tool_executions.idempotency_key"
)


def _is_idempotency_constraint_violation(error: IntegrityError) -> bool:
    original = error.orig
    diagnostic = getattr(original, "diag", None)
    constraint_name = getattr(diagnostic, "constraint_name", None)
    if isinstance(constraint_name, str):
        return constraint_name == IDEMPOTENCY_CONSTRAINT
    return bool(_SQLITE_IDEMPOTENCY_COLUMNS in str(original))


class ToolExecutionRepository:
    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self._session = session
        self._tenant_id = tenant_id

    def get_by_idempotency_key(
        self, *, tool_name: str, idempotency_key: str
    ) -> ToolExecution | None:
        statement = select(ToolExecution).where(
            ToolExecution.tenant_id == self._tenant_id,
            ToolExecution.tool_name == tool_name,
            ToolExecution.idempotency_key == idempotency_key,
        )
        return self._session.scalar(statement)

    def get_for_workflow_and_key(
        self, *, execution_id: UUID, tool_name: str, idempotency_key: str
    ) -> ToolExecution | None:
        statement = select(ToolExecution).where(
            ToolExecution.tenant_id == self._tenant_id,
            ToolExecution.execution_id == execution_id,
            ToolExecution.tool_name == tool_name,
            ToolExecution.idempotency_key == idempotency_key,
        )
        return self._session.scalar(statement)

    def get_for_update(self, execution_record_id: UUID) -> ToolExecution | None:
        statement = (
            select(ToolExecution)
            .where(
                ToolExecution.id == execution_record_id,
                ToolExecution.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        return self._session.scalar(statement)

    def get_by_idempotency_key_for_update(
        self, *, tool_name: str, idempotency_key: str
    ) -> ToolExecution | None:
        statement = (
            select(ToolExecution)
            .where(
                ToolExecution.tenant_id == self._tenant_id,
                ToolExecution.tool_name == tool_name,
                ToolExecution.idempotency_key == idempotency_key,
            )
            .with_for_update()
        )
        return self._session.scalar(statement)

    def get_started_for_workflow_for_update(self, execution_id: UUID) -> ToolExecution | None:
        statement = (
            select(ToolExecution)
            .where(
                ToolExecution.tenant_id == self._tenant_id,
                ToolExecution.execution_id == execution_id,
                ToolExecution.status == ToolExecutionStatus.STARTED,
            )
            .with_for_update()
        )
        return self._session.scalar(statement)

    def list_by_execution(self, execution_id: UUID) -> list[ToolExecution]:
        statement = (
            select(ToolExecution)
            .where(
                ToolExecution.tenant_id == self._tenant_id,
                ToolExecution.execution_id == execution_id,
            )
            .order_by(ToolExecution.created_at.asc())
        )
        return list(self._session.scalars(statement).all())

    def create(
        self,
        *,
        workflow_execution: WorkflowExecution,
        tool_name: str,
        idempotency_key: str,
        request_hash: str,
    ) -> ToolExecution:
        if workflow_execution.tenant_id != self._tenant_id:
            raise ValueError("WorkflowExecution must be loaded in this repository tenant scope")
        candidate = ToolExecution(
            id=uuid4(),
            tenant_id=self._tenant_id,
            execution_id=workflow_execution.id,
            tool_name=tool_name,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            status=ToolExecutionStatus.STARTED,
        )
        self._session.add(candidate)
        self._session.flush()
        return candidate

    @staticmethod
    def is_idempotency_constraint_violation(error: IntegrityError) -> bool:
        return _is_idempotency_constraint_violation(error)

    def update_outcome(
        self,
        *,
        execution_record_id: UUID,
        tool_name: str,
        idempotency_key: str,
        status: ToolExecutionStatus,
        result: dict[str, object] | None,
        error_code: str | None,
        finished_at: datetime,
    ) -> ToolExecution | None:
        statement = (
            update(ToolExecution)
            .where(
                ToolExecution.id == execution_record_id,
                ToolExecution.tenant_id == self._tenant_id,
                ToolExecution.tool_name == tool_name,
                ToolExecution.idempotency_key == idempotency_key,
                ToolExecution.status == ToolExecutionStatus.STARTED,
            )
            .values(
                status=status,
                result=result,
                error_code=error_code,
                finished_at=finished_at,
            )
            .execution_options(synchronize_session=False)
        )
        result_proxy = self._session.execute(statement)
        if getattr(result_proxy, "rowcount", None) != 1:
            return None
        refreshed = select(ToolExecution).where(
            ToolExecution.id == execution_record_id,
            ToolExecution.tenant_id == self._tenant_id,
            ToolExecution.tool_name == tool_name,
            ToolExecution.idempotency_key == idempotency_key,
        )
        return self._session.scalar(refreshed.execution_options(populate_existing=True))
