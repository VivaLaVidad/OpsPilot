"""Idempotent creation of a human-owned service-desk ticket."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.canonical_json import canonical_json_hash
from app.db.models.tickets import Ticket
from app.repositories.ticket import TicketRepository
from app.security.tenant import TenantContext
from app.services.exceptions import IdempotencyConflict


class TicketDepartmentUnavailable(Exception):
    """The configured IT support department is missing or outside the tenant."""


class ServiceDeskRequestUnavailable(Exception):
    """The request and workflow are not available in the caller's tenant scope."""


@dataclass(frozen=True, slots=True)
class TicketFallbackReceipt:
    id: UUID
    tenant_id: UUID
    requester_id: UUID
    department_id: UUID
    status: str
    idempotency_key: str
    request_hash: str
    created: bool


def _receipt(ticket: Ticket, *, created: bool) -> TicketFallbackReceipt:
    return TicketFallbackReceipt(
        id=ticket.id,
        tenant_id=ticket.tenant_id,
        requester_id=ticket.requester_id,
        department_id=ticket.department_id,
        status=ticket.status.value,
        idempotency_key=ticket.idempotency_key,
        request_hash=ticket.request_hash,
        created=created,
    )


class TicketFallbackService:
    """Own ticket transaction boundaries; its in-transaction method composes larger units."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        department_id: UUID | None,
    ) -> None:
        self._session_factory = session_factory
        self._department_id = department_id

    def create_or_get(
        self,
        *,
        context: TenantContext,
        service_desk_request_id: UUID,
        category: str,
        summary: str,
        diagnostic_summary: str | None = None,
    ) -> TicketFallbackReceipt:
        with self._session_factory() as session:
            if session.in_transaction():
                raise RuntimeError("TicketFallbackService requires a Session without a transaction")
            with session.begin():
                receipt = self.create_or_get_in_transaction(
                    session=session,
                    context=context,
                    service_desk_request_id=service_desk_request_id,
                    category=category,
                    summary=summary,
                    diagnostic_summary=diagnostic_summary,
                )
        return receipt

    def create_or_get_in_transaction(
        self,
        *,
        session: Session,
        context: TenantContext,
        service_desk_request_id: UUID,
        category: str,
        summary: str,
        diagnostic_summary: str | None = None,
    ) -> TicketFallbackReceipt:
        if not session.in_transaction():
            raise RuntimeError("create_or_get_in_transaction requires an active transaction")
        if self._department_id is None:
            raise TicketDepartmentUnavailable
        if not category or len(category) > 80 or not summary.strip() or len(summary) > 300:
            raise ValueError("Ticket category and summary are invalid")
        if diagnostic_summary is not None and len(diagnostic_summary) > 8000:
            raise ValueError("diagnostic_summary exceeds its storage limit")
        if context.actor_id is None:
            raise ServiceDeskRequestUnavailable

        repository = TicketRepository(session, context.tenant_id)
        key = f"service-desk:{service_desk_request_id}"
        if len(key) > 255:
            raise ValueError("Ticket idempotency key exceeds its storage limit")
        if not repository.validate_associations(
            requester_id=context.actor_id, department_id=self._department_id
        ):
            raise TicketDepartmentUnavailable
        request = repository.validate_request_workflow(
            request_id=service_desk_request_id,
            workflow_id=self._request_workflow_id(
                session, context.tenant_id, service_desk_request_id
            ),
            requester_id=context.actor_id,
        )
        if request is None:
            raise ServiceDeskRequestUnavailable
        service_request, workflow = request
        description = service_request.submitted_text
        if diagnostic_summary:
            description = f"{description}\n\nAgent handoff summary: {diagnostic_summary}"
        request_hash = canonical_json_hash(
            {
                "category": category,
                "department_id": str(self._department_id),
                "description": description,
                "request_id": str(service_request.id),
                "request_hash": service_request.request_hash,
                "requester_id": str(context.actor_id),
                "summary": summary,
                "workflow_execution_id": str(workflow.id),
            }
        )
        existing = repository.get_by_idempotency_key(key)
        if existing is not None:
            if existing.request_hash != request_hash:
                raise IdempotencyConflict
            return _receipt(existing, created=False)

        try:
            with session.begin_nested():
                ticket = repository.create(
                    requester_id=context.actor_id,
                    department_id=self._department_id,
                    category=category,
                    summary=summary,
                    description=description,
                    idempotency_key=key,
                    request_hash=request_hash,
                )
        except IntegrityError as error:
            if not repository.is_idempotency_constraint_violation(error):
                raise
            winner = repository.get_by_idempotency_key(key)
            if winner is None:
                raise
            if winner.request_hash != request_hash:
                raise IdempotencyConflict from None
            return _receipt(winner, created=False)
        return _receipt(ticket, created=True)

    @staticmethod
    def _request_workflow_id(session: Session, tenant_id: UUID, request_id: UUID) -> UUID:
        from sqlalchemy import select

        from app.db.models.service_desk import ServiceDeskRequest

        value = session.scalar(
            select(ServiceDeskRequest.workflow_execution_id).where(
                ServiceDeskRequest.id == request_id,
                ServiceDeskRequest.tenant_id == tenant_id,
            )
        )
        if value is None:
            raise ServiceDeskRequestUnavailable
        return value
