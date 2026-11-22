"""Atomic intake of employee IT service desk requests."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.canonical_json import canonical_json_hash
from app.db.models.enums import ServiceDeskOutcome
from app.db.models.service_desk import ServiceDeskRequest
from app.domain.workflow_lifecycle import WorkflowRequesterInvalid
from app.repositories.service_desk_request import ServiceDeskRequestRepository
from app.security.tenant import TenantContext
from app.services.exceptions import IdempotencyConflict
from app.services.workflow_execution import (
    WorkflowExecutionReceipt,
    WorkflowExecutionService,
)

_REQUEST_SCHEMA_VERSION = "service-desk-request-v1"
_MAX_SUBMITTED_TEXT_LENGTH = 4000


@dataclass(frozen=True, slots=True)
class ServiceDeskRequestReceipt:
    id: UUID
    tenant_id: UUID
    requester_id: UUID
    workflow_execution_id: UUID
    request_hash: str
    created: bool


@dataclass(frozen=True, slots=True)
class ServiceDeskIntakeReceipt:
    request: ServiceDeskRequestReceipt
    workflow: WorkflowExecutionReceipt


def _request_receipt(row: ServiceDeskRequest, *, created: bool) -> ServiceDeskRequestReceipt:
    return ServiceDeskRequestReceipt(
        id=row.id,
        tenant_id=row.tenant_id,
        requester_id=row.requester_id,
        workflow_execution_id=row.workflow_execution_id,
        request_hash=row.request_hash,
        created=created,
    )


class ServiceDeskIntakeService:
    """Owns the transaction that persists a request and its workflow together."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def accept_request(
        self,
        *,
        context: TenantContext,
        idempotency_key: str,
        submitted_text: str,
    ) -> ServiceDeskIntakeReceipt:
        if not isinstance(submitted_text, str):
            raise ValueError("submitted_text must be a string")
        normalized_text = unicodedata.normalize("NFC", submitted_text).strip()
        if (
            not normalized_text
            or len(submitted_text) > _MAX_SUBMITTED_TEXT_LENGTH
            or len(normalized_text) > _MAX_SUBMITTED_TEXT_LENGTH
        ):
            raise ValueError("submitted_text must contain 1 to 4000 characters")
        actor_id = context.actor_id
        if actor_id is None:
            raise WorkflowRequesterInvalid

        request_hash = canonical_json_hash(
            {
                "requester_id": str(actor_id),
                "schema_version": _REQUEST_SCHEMA_VERSION,
                "submitted_text": normalized_text,
            }
        )
        if self._session.in_transaction():
            raise RuntimeError(
                "ServiceDeskIntakeService requires a Session without an active transaction"
            )

        with self._session.begin():
            workflow = WorkflowExecutionService(self._session).create_or_get_in_transaction(
                context=context,
                idempotency_key=idempotency_key,
                workflow_type="service_desk_request",
                workflow_version="v1",
                request_data={
                    "request_hash": request_hash,
                    "schema_version": _REQUEST_SCHEMA_VERSION,
                    "submitted_text": normalized_text,
                },
            )
            repository = ServiceDeskRequestRepository(self._session, context.tenant_id)
            existing = repository.get_by_workflow_execution_id(workflow.id)
            if existing is not None:
                if existing.request_hash != request_hash:
                    raise IdempotencyConflict
                request = _request_receipt(existing, created=False)
            else:
                if not workflow.created:
                    raise RuntimeError(
                        "workflow exists without its atomic ServiceDeskRequest association"
                    )
                created = repository.create(
                    requester_id=actor_id,
                    workflow_execution_id=workflow.id,
                    submitted_text=submitted_text,
                    request_hash=request_hash,
                    outcome=ServiceDeskOutcome.PROCESSING.value,
                    result_text="请求已受理，正在处理中。",
                )
                request = _request_receipt(created, created=True)

        return ServiceDeskIntakeReceipt(request=request, workflow=workflow)
