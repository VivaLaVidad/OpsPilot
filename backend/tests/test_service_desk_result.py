from __future__ import annotations

from collections.abc import Iterator
from uuid import uuid4

import pytest
from app.db.base import Base
from app.db.models.enums import (
    ServiceDeskOutcome,
    TicketStatus,
    UserStatus,
    WorkflowExecutionStatus,
)
from app.db.models.identity import Department, User
from app.db.models.service_desk import ServiceDeskRequest
from app.db.models.tickets import Ticket
from app.db.models.workflow import WorkflowExecution
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.security.tenant import TenantContext
from app.services.exceptions import ConcurrentExecutionUpdate
from app.services.service_desk_intake import ServiceDeskIntakeService
from app.services.service_desk_result import ServiceDeskCompletionService
from app.services.workflow_execution import WorkflowExecutionService
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker


@pytest.fixture
def session_factory() -> Iterator[sessionmaker[Session]]:
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(engine, "begin")
    def begin_sqlite_transaction(connection) -> None:
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def _seed_running_request(
    factory: sessionmaker[Session],
) -> tuple[TenantContext, object, object, object]:
    tenant_id, actor_id, department_id = uuid4(), uuid4(), uuid4()
    context = TenantContext(tenant_id, actor_id, "development_config")
    with factory() as session:
        session.add_all(
            [
                Department(id=department_id, tenant_id=tenant_id, name="IT Support"),
                User(
                    id=actor_id,
                    tenant_id=tenant_id,
                    email=f"{actor_id}@example.test",
                    display_name="Requester",
                    status=UserStatus.ACTIVE,
                ),
            ]
        )
        session.commit()
    with factory() as session:
        intake = ServiceDeskIntakeService(session).accept_request(
            context=context,
            idempotency_key=f"completion-{uuid4()}",
            submitted_text="CRM 提示权限不足",
        )
    with factory() as session:
        running = WorkflowExecutionService(session).transition(
            context=context,
            execution_id=intake.workflow.id,
            target=WorkflowExecutionStatus.RUNNING,
            expected_version=intake.workflow.version,
        )
    return context, intake.request.id, running.version, department_id


def test_ticket_and_result_roll_back_when_workflow_cas_fails(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    context, request_id, expected_version, department_id = _seed_running_request(session_factory)

    def lose_cas(*_args, **_kwargs):
        return None

    monkeypatch.setattr(WorkflowExecutionRepository, "transition", lose_cas)
    with session_factory() as session:
        with pytest.raises(ConcurrentExecutionUpdate):
            ServiceDeskCompletionService(department_id=department_id).finalize(
                session=session,
                context=context,
                request_id=request_id,
                expected_workflow_version=expected_version,
                outcome=ServiceDeskOutcome.TICKET_CREATED,
                response="handoff",
                ticket_required=True,
            )

    with session_factory() as session:
        request = session.get(ServiceDeskRequest, request_id)
        workflow = session.scalar(select(WorkflowExecution))
        assert (
            request is not None
            and request.outcome == ServiceDeskOutcome.PROCESSING.value
            and request.ticket_id is None
        )
        assert workflow is not None and workflow.state is WorkflowExecutionStatus.RUNNING
        assert session.scalar(select(func.count()).select_from(Ticket)) == 0


def test_ticket_creation_sets_workflow_link_and_waiting_state_atomically(
    session_factory: sessionmaker[Session],
) -> None:
    context, request_id, expected_version, department_id = _seed_running_request(session_factory)
    with session_factory() as session:
        receipt = ServiceDeskCompletionService(department_id=department_id).finalize(
            session=session,
            context=context,
            request_id=request_id,
            expected_workflow_version=expected_version,
            outcome=ServiceDeskOutcome.TICKET_CREATED,
            response="handoff",
            ticket_required=True,
        )

    assert receipt.outcome is ServiceDeskOutcome.TICKET_CREATED
    assert receipt.ticket_id is not None
    assert receipt.workflow_status is WorkflowExecutionStatus.WAITING_USER
    with session_factory() as session:
        request = session.get(ServiceDeskRequest, request_id)
        workflow = session.scalar(select(WorkflowExecution))
        ticket = session.get(Ticket, receipt.ticket_id)
        assert request is not None and request.ticket_id == receipt.ticket_id
        assert request.outcome == ServiceDeskOutcome.TICKET_CREATED.value
        assert request.completed_at is not None
        assert workflow is not None and workflow.ticket_id == receipt.ticket_id
        assert workflow.state is WorkflowExecutionStatus.WAITING_USER
        assert ticket is not None and ticket.status is TicketStatus.OPEN
