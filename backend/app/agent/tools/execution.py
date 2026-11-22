"""ToolExecution-backed execution and safe replay for service status queries."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.agent.tools.service_status import (
    ServiceStatusQuery,
    ServiceStatusResult,
    ServiceStatusTool,
)
from app.db.models.enums import ToolExecutionStatus
from app.security.tenant import TenantContext
from app.services.tool_execution import ToolExecutionReceipt, ToolExecutionService

TOOL_NAME = "query_service_status"
TOOL_OPERATION_VERSION = "service-status-v1"


class ServiceStatusExecutionError(Exception):
    """Sanitized failure at the ledger/tool boundary."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class ServiceStatusExecutionReceipt:
    tool_execution_id: UUID
    status: ToolExecutionStatus
    result: ServiceStatusResult | None
    created: bool


class ServiceStatusToolExecutor:
    """Persist a start row before invoking the read-only tool and reuse terminal results."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        tool: ServiceStatusTool,
    ) -> None:
        self._session_factory = session_factory
        self._tool = tool

    def execute(
        self,
        *,
        context: TenantContext,
        workflow_execution_id: UUID,
        query: ServiceStatusQuery,
        idempotency_key: str,
    ) -> ServiceStatusExecutionReceipt:
        parameters = query.model_dump(mode="json")
        with self._session_factory() as session:
            registration = ToolExecutionService(session).register_or_get(
                context=context,
                execution_id=workflow_execution_id,
                tool_name=TOOL_NAME,
                idempotency_key=idempotency_key,
                parameters=parameters,
                operation_version=TOOL_OPERATION_VERSION,
            )

        if not registration.created:
            return self._replay(registration=registration)

        try:
            result = ServiceStatusResult.model_validate(self._tool.query(query), strict=True)
            if result.software_identifier != query.software_identifier:
                raise ValueError("Status tool returned a different allowlisted software")
        except Exception:
            try:
                self._record_outcome(
                    context=context,
                    workflow_execution_id=workflow_execution_id,
                    idempotency_key=idempotency_key,
                    status=ToolExecutionStatus.FAILED,
                    error_code="TOOL_EXECUTION_FAILED",
                )
            except Exception:
                raise ServiceStatusExecutionError("TOOL_OUTCOME_PERSISTENCE_FAILED") from None
            raise ServiceStatusExecutionError("TOOL_EXECUTION_FAILED") from None

        try:
            self._record_outcome(
                context=context,
                workflow_execution_id=workflow_execution_id,
                idempotency_key=idempotency_key,
                status=ToolExecutionStatus.SUCCEEDED,
                result=result.model_dump(mode="json"),
            )
        except Exception:
            # A lost outcome write leaves STARTED. A later invocation reports the
            # unresolved state instead of invoking the tool again.
            raise ServiceStatusExecutionError("TOOL_OUTCOME_PERSISTENCE_FAILED") from None
        return ServiceStatusExecutionReceipt(
            tool_execution_id=registration.id,
            status=ToolExecutionStatus.SUCCEEDED,
            result=result,
            created=True,
        )

    @staticmethod
    def _replay(*, registration: ToolExecutionReceipt) -> ServiceStatusExecutionReceipt:
        if registration.status is ToolExecutionStatus.SUCCEEDED and registration.result is not None:
            try:
                result = ServiceStatusResult.model_validate_json(
                    json.dumps(dict(registration.result)), strict=True
                )
            except Exception:
                raise ServiceStatusExecutionError("TOOL_RESULT_INVALID") from None
            return ServiceStatusExecutionReceipt(
                tool_execution_id=registration.id,
                status=registration.status,
                result=result,
                created=False,
            )
        if registration.status is ToolExecutionStatus.STARTED:
            # A start row can represent an in-flight call or a crashed process. Without
            # a lease/worker protocol, converting it to UNKNOWN could race a live caller.
            # Never re-run it automatically; an operator/recovery workflow must resolve it.
            raise ServiceStatusExecutionError("TOOL_EXECUTION_IN_PROGRESS")
        raise ServiceStatusExecutionError("TOOL_RESULT_UNAVAILABLE")

    def _record_outcome(
        self,
        *,
        context: TenantContext,
        workflow_execution_id: UUID,
        idempotency_key: str,
        status: ToolExecutionStatus,
        result: Mapping[str, object] | None = None,
        error_code: str | None = None,
    ) -> None:
        with self._session_factory() as session:
            ToolExecutionService(session).record_outcome(
                context=context,
                execution_id=workflow_execution_id,
                tool_name=TOOL_NAME,
                idempotency_key=idempotency_key,
                status=status,
                result=result,
                error_code=error_code,
            )
