from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from app.db.base import Base
from app.db.models.enums import (
    TicketPriority,
    TicketStatus,
    UserStatus,
    WorkflowExecutionStatus,
)
from app.db.models.identity import Department, User
from app.db.models.tickets import Ticket
from app.db.models.workflow import WorkflowExecution
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.services.exceptions import (
    InvalidWorkflowExecutionTransition,
    WorkflowExecutionNotFound,
    WorkflowRequesterInvalid,
)
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker


@pytest.fixture
def session_factory() -> Iterator[sessionmaker[Session]]:
    engine = create_engine("sqlite+pysqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def _user(
    session: Session,
    tenant_id: UUID,
    *,
    user_id: UUID | None = None,
    status: UserStatus = UserStatus.ACTIVE,
    deleted_at: datetime | None = None,
) -> User:
    user = User(
        id=user_id or uuid4(),
        tenant_id=tenant_id,
        email=f"{uuid4()}@example.test",
        display_name="Repository test user",
        status=status,
        deleted_at=deleted_at,
    )
    session.add(user)
    session.flush()
    return user


def _ticket(session: Session, tenant_id: UUID, requester_id: UUID) -> Ticket:
    department = Department(id=uuid4(), tenant_id=tenant_id, name=f"Dept-{uuid4()}")
    session.add(department)
    session.flush()
    ticket = Ticket(
        id=uuid4(),
        tenant_id=tenant_id,
        requester_id=requester_id,
        department_id=department.id,
        category="access",
        summary="Request software access",
        description="A test ticket",
        priority=TicketPriority.NORMAL,
        status=TicketStatus.OPEN,
        idempotency_key=str(uuid4()),
        request_hash="ticket-request-hash",
    )
    session.add(ticket)
    session.flush()
    return ticket


def _create_direct(
    repository: WorkflowExecutionRepository,
    requester_id: UUID,
    *,
    ticket_id: UUID | None = None,
) -> WorkflowExecution:
    return repository.create(
        execution_id=uuid4(),
        requester_id=requester_id,
        ticket_id=ticket_id,
        graph_thread_id=f"thread-{uuid4()}",
        idempotency_key=f"key-{uuid4()}",
        request_hash="workflow-request-hash",
    )


def test_repository_create_accepts_active_same_tenant_requester_and_ticket(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _user(session, tenant_id)
        ticket = _ticket(session, tenant_id, requester.id)
        session.commit()

        with session.begin():
            row = _create_direct(
                WorkflowExecutionRepository(session, tenant_id),
                requester.id,
                ticket_id=ticket.id,
            )
        assert row.requester_id == requester.id
        assert row.ticket_id == ticket.id
        assert row.tenant_id == tenant_id


@pytest.mark.parametrize("case", ["missing", "other_tenant", "disabled", "deleted"])
def test_repository_create_rejects_invalid_requester(
    session_factory: sessionmaker[Session], case: str
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester_id = uuid4()
        if case != "missing":
            _user(
                session,
                uuid4() if case == "other_tenant" else tenant_id,
                user_id=requester_id,
                status=UserStatus.DISABLED if case == "disabled" else UserStatus.ACTIVE,
                deleted_at=datetime.now(UTC) if case == "deleted" else None,
            )
        session.commit()

        with pytest.raises(WorkflowRequesterInvalid):
            with session.begin():
                _create_direct(WorkflowExecutionRepository(session, tenant_id), requester_id)
        assert session.scalar(select(WorkflowExecution)) is None


@pytest.mark.parametrize("case", ["missing", "other_tenant", "deleted"])
def test_repository_create_rejects_invalid_ticket(
    session_factory: sessionmaker[Session], case: str
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _user(session, tenant_id)
        ticket_id = uuid4()
        if case != "missing":
            ticket_tenant = uuid4() if case == "other_tenant" else tenant_id
            ticket_requester = (
                requester if ticket_tenant == tenant_id else _user(session, ticket_tenant)
            )
            ticket = _ticket(session, ticket_tenant, ticket_requester.id)
            if case == "deleted":
                ticket.deleted_at = datetime.now(UTC)
            ticket_id = ticket.id
        session.commit()

        with pytest.raises(WorkflowExecutionNotFound):
            with session.begin():
                _create_direct(
                    WorkflowExecutionRepository(session, tenant_id),
                    requester.id,
                    ticket_id=ticket_id,
                )
        assert session.scalar(select(WorkflowExecution)) is None


def test_repository_create_failure_rolls_back_and_session_remains_usable(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        inactive = _user(session, tenant_id, status=UserStatus.DISABLED)
        active = _user(session, tenant_id)
        session.commit()
        repository = WorkflowExecutionRepository(session, tenant_id)

        with pytest.raises(WorkflowRequesterInvalid):
            with session.begin():
                _create_direct(repository, inactive.id)
        assert not session.in_transaction()
        with session.begin():
            assert session.scalar(select(WorkflowExecution)) is None

        with session.begin():
            created = _create_direct(repository, active.id)
        assert session.get(WorkflowExecution, created.id) is not None


_ALLOWED_TRANSITIONS = [
    (WorkflowExecutionStatus.QUEUED, WorkflowExecutionStatus.RUNNING),
    (WorkflowExecutionStatus.QUEUED, WorkflowExecutionStatus.CANCELLED),
    (WorkflowExecutionStatus.RUNNING, WorkflowExecutionStatus.WAITING_USER),
    (WorkflowExecutionStatus.RUNNING, WorkflowExecutionStatus.SUCCEEDED),
    (WorkflowExecutionStatus.RUNNING, WorkflowExecutionStatus.FAILED),
    (WorkflowExecutionStatus.RUNNING, WorkflowExecutionStatus.RETRYABLE),
    (WorkflowExecutionStatus.RUNNING, WorkflowExecutionStatus.CANCELLED),
    (WorkflowExecutionStatus.WAITING_USER, WorkflowExecutionStatus.RUNNING),
    (WorkflowExecutionStatus.WAITING_USER, WorkflowExecutionStatus.CANCELLED),
    (WorkflowExecutionStatus.RETRYABLE, WorkflowExecutionStatus.RUNNING),
    (WorkflowExecutionStatus.RETRYABLE, WorkflowExecutionStatus.CANCELLED),
]
_INVALID_TRANSITIONS = [
    (WorkflowExecutionStatus.QUEUED, WorkflowExecutionStatus.WAITING_APPROVAL),
    (WorkflowExecutionStatus.WAITING_APPROVAL, WorkflowExecutionStatus.RUNNING),
    (WorkflowExecutionStatus.SUCCEEDED, WorkflowExecutionStatus.RUNNING),
    (WorkflowExecutionStatus.FAILED, WorkflowExecutionStatus.SUCCEEDED),
    (WorkflowExecutionStatus.CANCELLED, WorkflowExecutionStatus.RUNNING),
]


def _seed_execution(
    session: Session, tenant_id: UUID, state: WorkflowExecutionStatus
) -> WorkflowExecution:
    requester = _user(session, tenant_id)
    execution = WorkflowExecution(
        id=uuid4(),
        tenant_id=tenant_id,
        requester_id=requester.id,
        graph_thread_id=f"thread-{uuid4()}",
        state=state,
        attempt=3,
        version=1,
        idempotency_key=f"run-{uuid4()}",
        request_hash="seed-hash",
    )
    session.add(execution)
    session.commit()
    return execution


@pytest.mark.parametrize(("source", "target"), _ALLOWED_TRANSITIONS)
def test_repository_transition_directly_allows_only_frozen_edges(
    session_factory: sessionmaker[Session],
    source: WorkflowExecutionStatus,
    target: WorkflowExecutionStatus,
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        execution = _seed_execution(session, tenant_id, source)
        with session.begin():
            updated = WorkflowExecutionRepository(session, tenant_id).transition(
                execution_id=execution.id,
                expected_version=1,
                expected_state=source,
                target_state=target,
                error_code=None,
            )
        assert updated is not None
        assert updated.state is target
        assert updated.version == 2
        increment = (
            source
            in {
                WorkflowExecutionStatus.QUEUED,
                WorkflowExecutionStatus.RETRYABLE,
            }
            and target is WorkflowExecutionStatus.RUNNING
        )
        assert updated.attempt == 3 + int(increment)


@pytest.mark.parametrize(("source", "target"), _INVALID_TRANSITIONS)
def test_repository_transition_directly_rejects_forbidden_edges_without_mutation(
    session_factory: sessionmaker[Session],
    source: WorkflowExecutionStatus,
    target: WorkflowExecutionStatus,
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        execution = _seed_execution(session, tenant_id, source)
        with pytest.raises(InvalidWorkflowExecutionTransition):
            with session.begin():
                WorkflowExecutionRepository(session, tenant_id).transition(
                    execution_id=execution.id,
                    expected_version=1,
                    expected_state=source,
                    target_state=target,
                    error_code="should-not-write",
                )
        unchanged = session.get(WorkflowExecution, execution.id)
        assert unchanged is not None
        assert unchanged.state is source
        assert unchanged.version == 1
        assert unchanged.attempt == 3
        assert unchanged.error_code is None


@pytest.mark.parametrize(
    ("tenant_matches", "expected_version", "expected_state"),
    [
        (False, 1, WorkflowExecutionStatus.QUEUED),
        (True, 9, WorkflowExecutionStatus.QUEUED),
        (True, 1, WorkflowExecutionStatus.RUNNING),
    ],
)
def test_repository_transition_cas_mismatch_returns_no_update(
    session_factory: sessionmaker[Session],
    tenant_matches: bool,
    expected_version: int,
    expected_state: WorkflowExecutionStatus,
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        execution = _seed_execution(session, tenant_id, WorkflowExecutionStatus.QUEUED)
        repository_tenant = tenant_id if tenant_matches else uuid4()
        with session.begin():
            result = WorkflowExecutionRepository(session, repository_tenant).transition(
                execution_id=execution.id,
                expected_version=expected_version,
                expected_state=expected_state,
                target_state=WorkflowExecutionStatus.CANCELLED,
                error_code=None,
            )
        assert result is None
        unchanged = session.get(WorkflowExecution, execution.id)
        assert unchanged is not None
        assert unchanged.state is WorkflowExecutionStatus.QUEUED
        assert unchanged.version == 1
        assert unchanged.attempt == 3
