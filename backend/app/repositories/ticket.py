"""Tenant-scoped persistence operations for service-desk fallback tickets."""

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models.enums import TicketPriority, TicketStatus, UserStatus
from app.db.models.identity import Department, User
from app.db.models.service_desk import ServiceDeskRequest
from app.db.models.tickets import Ticket
from app.db.models.workflow import WorkflowExecution

IDEMPOTENCY_CONSTRAINT = "uq_tickets_tenant_idempotency"
_SQLITE_IDEMPOTENCY_COLUMNS = "tickets.tenant_id, tickets.idempotency_key"


class TicketAssociationInvalid(Exception):
    """The requester or support department is not valid in this tenant."""


class TicketRepository:
    """Persist tickets without taking ownership of the surrounding transaction."""

    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self._session = session
        self._tenant_id = tenant_id

    def get(self, ticket_id: UUID) -> Ticket | None:
        return self._session.scalar(
            select(Ticket).where(
                Ticket.id == ticket_id,
                Ticket.tenant_id == self._tenant_id,
                Ticket.deleted_at.is_(None),
            )
        )

    def get_by_idempotency_key(self, key: str) -> Ticket | None:
        return self._session.scalar(
            select(Ticket).where(
                Ticket.tenant_id == self._tenant_id,
                Ticket.idempotency_key == key,
                Ticket.deleted_at.is_(None),
            )
        )

    def validate_associations(self, *, requester_id: UUID, department_id: UUID) -> bool:
        requester = self._session.scalar(
            select(User.id)
            .where(
                User.id == requester_id,
                User.tenant_id == self._tenant_id,
                User.status == UserStatus.ACTIVE,
                User.deleted_at.is_(None),
            )
            .with_for_update()
        )
        department = self._session.scalar(
            select(Department.id)
            .where(
                Department.id == department_id,
                Department.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        return requester is not None and department is not None

    def validate_request_workflow(
        self, *, request_id: UUID, workflow_id: UUID, requester_id: UUID
    ) -> tuple[ServiceDeskRequest, WorkflowExecution] | None:
        request = self._session.scalar(
            select(ServiceDeskRequest)
            .where(
                ServiceDeskRequest.id == request_id,
                ServiceDeskRequest.tenant_id == self._tenant_id,
                ServiceDeskRequest.requester_id == requester_id,
            )
            .with_for_update()
        )
        workflow = self._session.scalar(
            select(WorkflowExecution)
            .where(
                WorkflowExecution.id == workflow_id,
                WorkflowExecution.tenant_id == self._tenant_id,
                WorkflowExecution.requester_id == requester_id,
            )
            .with_for_update()
        )
        if request is None or workflow is None:
            return None
        if request.workflow_execution_id != workflow.id:
            return None
        return request, workflow

    def create(
        self,
        *,
        requester_id: UUID,
        department_id: UUID,
        category: str,
        summary: str,
        description: str,
        idempotency_key: str,
        request_hash: str,
    ) -> Ticket:
        if not self.validate_associations(requester_id=requester_id, department_id=department_id):
            raise TicketAssociationInvalid
        row = Ticket(
            id=uuid4(),
            tenant_id=self._tenant_id,
            requester_id=requester_id,
            department_id=department_id,
            category=category,
            summary=summary,
            description=description,
            priority=TicketPriority.NORMAL,
            status=TicketStatus.OPEN,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        self._session.add(row)
        self._session.flush()
        return row

    @staticmethod
    def is_idempotency_constraint_violation(error: IntegrityError) -> bool:
        diagnostic = getattr(error.orig, "diag", None)
        constraint_name = getattr(diagnostic, "constraint_name", None)
        if isinstance(constraint_name, str):
            return constraint_name == IDEMPOTENCY_CONSTRAINT
        return _SQLITE_IDEMPOTENCY_COLUMNS in str(error.orig)
