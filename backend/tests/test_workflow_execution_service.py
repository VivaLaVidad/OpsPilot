from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from app.db.base import Base
from app.db.models.enums import TicketPriority, TicketStatus, UserStatus, WorkflowExecutionStatus
from app.db.models.identity import Department, User
from app.db.models.tickets import Ticket
from app.db.models.workflow import WorkflowExecution
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.security.tenant import TenantContext
from app.services.exceptions import (
    ConcurrentExecutionUpdate,
    IdempotencyConflict,
    InvalidWorkflowExecutionTransition,
    WorkflowExecutionNotFound,
    WorkflowRequesterInvalid,
)
from app.services.workflow_execution import WorkflowExecutionService
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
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


def _seed_user(
    session: Session,
    *,
    tenant_id: UUID,
    user_id: UUID | None = None,
    status: UserStatus = UserStatus.ACTIVE,
    deleted_at: datetime | None = None,
) -> User:
    user = User(
        id=user_id or uuid4(),
        tenant_id=tenant_id,
        email=f"{uuid4()}@example.test",
        display_name="Demo Requester",
        status=status,
        deleted_at=deleted_at,
    )
    session.add(user)
    session.commit()
    return user


def _seed_ticket(session: Session, *, tenant_id: UUID, requester_id: UUID) -> Ticket:
    department = Department(id=uuid4(), tenant_id=tenant_id, name=f"Dept-{uuid4()}")
    session.add(department)
    session.flush()
    ticket = Ticket(
        id=uuid4(),
        tenant_id=tenant_id,
        requester_id=requester_id,
        department_id=department.id,
        category="access",
        summary="Request internal software access",
        description="Need access for work",
        priority=TicketPriority.NORMAL,
        status=TicketStatus.OPEN,
        idempotency_key=str(uuid4()),
        request_hash="test-hash",
    )
    session.add(ticket)
    session.commit()
    return ticket


def _context(tenant_id: UUID, actor_id: UUID | None) -> TenantContext:
    return TenantContext(tenant_id, actor_id, "development_config")


def _create(
    service: WorkflowExecutionService,
    context: TenantContext,
    *,
    key: str = "request-1",
    request_data: dict[str, object] | None = None,
    ticket_id: UUID | None = None,
    workflow_type: str = "internal_access_request",
):
    return service.create_or_get(
        context=context,
        idempotency_key=key,
        workflow_type=workflow_type,
        request_data=request_data or {"system": "build-console", "action": "grant"},
        ticket_id=ticket_id,
        workflow_version="v1",
    )


def test_create_requires_actor_id(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        service = WorkflowExecutionService(session)
        with pytest.raises(WorkflowRequesterInvalid):
            _create(service, _context(uuid4(), None))


def test_service_rejects_session_with_autobegun_transaction(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        user = _seed_user(session, tenant_id=tenant_id)
        session.execute(select(1))
        with pytest.raises(RuntimeError, match="without an active transaction"):
            _create(WorkflowExecutionService(session), _context(tenant_id, user.id))
        session.rollback()


@pytest.mark.parametrize("case", ["missing", "other_tenant", "disabled", "deleted"])
def test_create_rejects_untrusted_or_inactive_requester(
    session_factory: sessionmaker[Session], case: str
) -> None:
    tenant_id = uuid4()
    actor_id = uuid4()
    with session_factory() as session:
        if case != "missing":
            _seed_user(
                session,
                tenant_id=uuid4() if case == "other_tenant" else tenant_id,
                user_id=actor_id,
                status=UserStatus.DISABLED if case == "disabled" else UserStatus.ACTIVE,
                deleted_at=datetime.now(UTC) if case == "deleted" else None,
            )
        with pytest.raises(WorkflowRequesterInvalid):
            _create(WorkflowExecutionService(session), _context(tenant_id, actor_id))
        assert session.scalar(select(WorkflowExecution)) is None


def test_create_valid_requester_and_server_generated_thread_id(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        user = _seed_user(session, tenant_id=tenant_id)
        receipt = _create(WorkflowExecutionService(session), _context(tenant_id, user.id))
        assert receipt.created is True
        assert receipt.state is WorkflowExecutionStatus.QUEUED
        assert receipt.requester_id == user.id
        assert receipt.graph_thread_id
        assert receipt.idempotency_key == "request-1"


def test_idempotent_create_returns_same_record_for_same_semantics(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        user = _seed_user(session, tenant_id=tenant_id)
        service = WorkflowExecutionService(session)
        first = _create(service, _context(tenant_id, user.id))
        second = _create(service, _context(tenant_id, user.id))
        assert first.id == second.id
        assert second.created is False
        assert first.graph_thread_id == second.graph_thread_id


def test_idempotency_conflicts_on_different_semantics(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        user = _seed_user(session, tenant_id=tenant_id)
        service = WorkflowExecutionService(session)
        _create(service, _context(tenant_id, user.id))
        with pytest.raises(IdempotencyConflict):
            _create(
                service,
                _context(tenant_id, user.id),
                request_data={"system": "source-control", "action": "grant"},
            )


def test_same_key_is_isolated_between_tenants_and_workflow_types(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    with session_factory() as session:
        user_a = _seed_user(session, tenant_id=tenant_a)
        user_b = _seed_user(session, tenant_id=tenant_b)
        service = WorkflowExecutionService(session)
        first = _create(service, _context(tenant_a, user_a.id))
        other_tenant = _create(service, _context(tenant_b, user_b.id))
        assert first.id != other_tenant.id
        with pytest.raises(IdempotencyConflict):
            _create(
                service,
                _context(tenant_a, user_a.id),
                workflow_type="software_installation",
            )


def test_same_tenant_key_does_not_disclose_other_requester_execution(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        first_user = _seed_user(session, tenant_id=tenant_id)
        second_user = _seed_user(session, tenant_id=tenant_id)
        service = WorkflowExecutionService(session)
        _create(service, _context(tenant_id, first_user.id))
        with pytest.raises(WorkflowExecutionNotFound):
            _create(service, _context(tenant_id, second_user.id))


def test_optional_ticket_must_be_in_same_tenant(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id, other_tenant = uuid4(), uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id=tenant_id)
        department = Department(id=uuid4(), tenant_id=other_tenant, name="Other Dept")
        other_user = User(
            id=uuid4(), tenant_id=other_tenant, email="other@example.test", display_name="Other"
        )
        session.add_all([department, other_user])
        session.flush()
        ticket = Ticket(
            id=uuid4(),
            tenant_id=other_tenant,
            requester_id=other_user.id,
            department_id=department.id,
            category="access",
            summary="Access request",
            description="Request access",
            priority=TicketPriority.NORMAL,
            status=TicketStatus.OPEN,
            idempotency_key="ticket-key",
            request_hash="hash",
        )
        session.add(ticket)
        session.commit()
        with pytest.raises(WorkflowExecutionNotFound):
            _create(
                WorkflowExecutionService(session),
                _context(tenant_id, requester.id),
                ticket_id=ticket.id,
            )


def test_ticket_identity_is_part_of_workflow_idempotency_hash(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id=tenant_id)
        first_ticket = _seed_ticket(session, tenant_id=tenant_id, requester_id=requester.id)
        second_ticket = _seed_ticket(session, tenant_id=tenant_id, requester_id=requester.id)
        service = WorkflowExecutionService(session)
        context = _context(tenant_id, requester.id)
        first = _create(service, context, ticket_id=first_ticket.id)
        assert first.ticket_id == first_ticket.id
        with pytest.raises(IdempotencyConflict):
            _create(service, context, ticket_id=second_ticket.id)


def test_get_is_tenant_scoped_and_hides_other_tenant(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    with session_factory() as session:
        user = _seed_user(session, tenant_id=tenant_a)
        receipt = _create(WorkflowExecutionService(session), _context(tenant_a, user.id))
        with pytest.raises(WorkflowExecutionNotFound):
            WorkflowExecutionService(session).get(
                context=_context(tenant_b, uuid4()), execution_id=receipt.id
            )
        with pytest.raises(WorkflowExecutionNotFound):
            WorkflowExecutionService(session).transition(
                context=_context(tenant_b, uuid4()),
                execution_id=receipt.id,
                target=WorkflowExecutionStatus.CANCELLED,
                expected_version=receipt.version,
            )
        current = session.scalar(
            select(WorkflowExecution).where(WorkflowExecution.id == receipt.id)
        )
        assert current is not None
        assert current.state is WorkflowExecutionStatus.QUEUED


@pytest.mark.parametrize(
    ("source", "target", "allowed"),
    [
        (WorkflowExecutionStatus.QUEUED, WorkflowExecutionStatus.RUNNING, True),
        (WorkflowExecutionStatus.QUEUED, WorkflowExecutionStatus.CANCELLED, True),
        (WorkflowExecutionStatus.RUNNING, WorkflowExecutionStatus.WAITING_USER, True),
        (WorkflowExecutionStatus.RUNNING, WorkflowExecutionStatus.SUCCEEDED, True),
        (WorkflowExecutionStatus.RUNNING, WorkflowExecutionStatus.FAILED, True),
        (WorkflowExecutionStatus.RUNNING, WorkflowExecutionStatus.RETRYABLE, True),
        (WorkflowExecutionStatus.RUNNING, WorkflowExecutionStatus.CANCELLED, True),
        (WorkflowExecutionStatus.WAITING_USER, WorkflowExecutionStatus.RUNNING, True),
        (WorkflowExecutionStatus.WAITING_USER, WorkflowExecutionStatus.CANCELLED, True),
        (WorkflowExecutionStatus.RETRYABLE, WorkflowExecutionStatus.RUNNING, True),
        (WorkflowExecutionStatus.RETRYABLE, WorkflowExecutionStatus.CANCELLED, True),
        (WorkflowExecutionStatus.QUEUED, WorkflowExecutionStatus.WAITING_APPROVAL, False),
        (WorkflowExecutionStatus.SUCCEEDED, WorkflowExecutionStatus.RUNNING, False),
        (WorkflowExecutionStatus.FAILED, WorkflowExecutionStatus.RUNNING, False),
        (WorkflowExecutionStatus.CANCELLED, WorkflowExecutionStatus.RUNNING, False),
    ],
)
def test_transition_rules_and_attempt_semantics(
    session_factory: sessionmaker[Session],
    source: WorkflowExecutionStatus,
    target: WorkflowExecutionStatus,
    allowed: bool,
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        user = _seed_user(session, tenant_id=tenant_id)
        service = WorkflowExecutionService(session)
        receipt = _create(service, _context(tenant_id, user.id))
        if source is not WorkflowExecutionStatus.QUEUED:
            receipt = service.transition(
                context=_context(tenant_id, user.id),
                execution_id=receipt.id,
                target=WorkflowExecutionStatus.RUNNING,
                expected_version=receipt.version,
            )
            if source is not WorkflowExecutionStatus.RUNNING:
                receipt = service.transition(
                    context=_context(tenant_id, user.id),
                    execution_id=receipt.id,
                    target=source,
                    expected_version=receipt.version,
                )
        if allowed:
            updated = service.transition(
                context=_context(tenant_id, user.id),
                execution_id=receipt.id,
                target=target,
                expected_version=receipt.version,
            )
            assert updated.state is target
            expected_attempt = receipt.attempt + int(
                source in {WorkflowExecutionStatus.QUEUED, WorkflowExecutionStatus.RETRYABLE}
                and target is WorkflowExecutionStatus.RUNNING
            )
            assert updated.attempt == expected_attempt
            assert updated.version == receipt.version + 1
        else:
            with pytest.raises(InvalidWorkflowExecutionTransition):
                service.transition(
                    context=_context(tenant_id, user.id),
                    execution_id=receipt.id,
                    target=target,
                    expected_version=receipt.version,
                )


def test_stale_version_is_a_concurrency_conflict(session_factory: sessionmaker[Session]) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        user = _seed_user(session, tenant_id=tenant_id)
        service = WorkflowExecutionService(session)
        receipt = _create(service, _context(tenant_id, user.id))
        service.transition(
            context=_context(tenant_id, user.id),
            execution_id=receipt.id,
            target=WorkflowExecutionStatus.RUNNING,
            expected_version=receipt.version,
        )
        with pytest.raises(ConcurrentExecutionUpdate):
            service.transition(
                context=_context(tenant_id, user.id),
                execution_id=receipt.id,
                target=WorkflowExecutionStatus.CANCELLED,
                expected_version=receipt.version,
            )


def test_business_failure_rolls_back_workflow_creation(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        _seed_user(session, tenant_id=tenant_id)
        service = WorkflowExecutionService(session)
        with pytest.raises(WorkflowRequesterInvalid):
            _create(service, _context(tenant_id, uuid4()))
        assert session.scalar(select(WorkflowExecution)) is None


def test_commit_failure_rolls_back_new_workflow(session_factory: sessionmaker[Session]) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        user = _seed_user(session, tenant_id=tenant_id)

        def fail_commit(_session: Session) -> None:
            raise RuntimeError("synthetic commit failure")

        event.listen(session, "before_commit", fail_commit)
        with pytest.raises(RuntimeError, match="synthetic commit failure"):
            _create(WorkflowExecutionService(session), _context(tenant_id, user.id))
        event.remove(session, "before_commit", fail_commit)
        assert session.scalar(select(WorkflowExecution)) is None


def test_exact_idempotency_constraint_conflict_is_resolved_as_duplicate(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        user = _seed_user(session, tenant_id=tenant_id)
        service = WorkflowExecutionService(session)
        original = _create(service, _context(tenant_id, user.id))
        repository_class = WorkflowExecutionRepository
        original_lookup = repository_class.get_by_idempotency_key
        calls = 0

        def miss_once(repository, idempotency_key: str):
            nonlocal calls
            calls += 1
            if calls == 1:
                return None
            return original_lookup(repository, idempotency_key)

        monkeypatch.setattr(repository_class, "get_by_idempotency_key", miss_once)
        duplicate = _create(service, _context(tenant_id, user.id))
        assert duplicate.id == original.id
        assert duplicate.created is False
        assert calls == 2


def test_other_integrity_error_is_not_reported_as_idempotency_conflict(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A duplicate graph_thread_id violates a different unique key and must remain an
    # IntegrityError; the Service must only translate its declared idempotency key.
    tenant_id = uuid4()
    with session_factory() as session:
        user = _seed_user(session, tenant_id=tenant_id)
        service = WorkflowExecutionService(session)
        first = _create(service, _context(tenant_id, user.id))
        graph_uuid = UUID(first.graph_thread_id.removeprefix("ops-"))
        values = iter([uuid4(), graph_uuid])
        monkeypatch.setattr("app.services.workflow_execution.uuid4", lambda: next(values))
        with pytest.raises(IntegrityError):
            _create(service, _context(tenant_id, user.id), key="other-key")
