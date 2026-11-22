from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from app.core.canonical_json import canonical_json_hash
from app.db.base import Base
from app.db.models.enums import UserStatus
from app.db.models.identity import User
from app.db.models.service_desk import ServiceDeskRequest
from app.db.models.workflow import WorkflowExecution
from app.repositories.service_desk_request import ServiceDeskRequestRepository
from app.security.tenant import TenantContext
from app.services.exceptions import (
    IdempotencyConflict,
    WorkflowExecutionNotFound,
    WorkflowRequesterInvalid,
)
from app.services.service_desk_intake import ServiceDeskIntakeService
from app.services.workflow_execution import WorkflowExecutionService
from sqlalchemy import create_engine, event, func, select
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

    @event.listens_for(engine, "begin")
    def begin_sqlite_transaction(connection) -> None:
        # SQLite's legacy driver defers BEGIN; SAVEPOINT alone can otherwise
        # release the first write outside the logical outer transaction.
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def _seed_user(
    session: Session,
    tenant_id: UUID,
    *,
    status: UserStatus = UserStatus.ACTIVE,
    deleted_at: datetime | None = None,
) -> User:
    user = User(
        id=uuid4(),
        tenant_id=tenant_id,
        email=f"{uuid4()}@example.test",
        display_name="Service desk requester",
        status=status,
        deleted_at=deleted_at,
    )
    session.add(user)
    session.commit()
    return user


def _context(tenant_id: UUID, actor_id: UUID | None) -> TenantContext:
    return TenantContext(tenant_id, actor_id, "development_config")


def _create_workflow(session: Session, tenant_id: UUID, actor_id: UUID, *, key: str):
    return WorkflowExecutionService(session).create_or_get(
        context=_context(tenant_id, actor_id),
        idempotency_key=key,
        workflow_type="service_desk_request",
        request_data={"submitted_text": f"Seed {key}"},
    )


def test_intake_persists_request_and_workflow_as_one_business_record(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    message = "  我无法登录 CRM，提示权限不足。  "
    normalized = "我无法登录 CRM，提示权限不足。"
    with session_factory() as session:
        requester = _seed_user(session, tenant_id)

        result = ServiceDeskIntakeService(session).accept_request(
            context=_context(tenant_id, requester.id),
            idempotency_key="intake-1",
            submitted_text=message,
        )

        stored = session.scalar(select(ServiceDeskRequest))
        workflow_count = session.scalar(select(func.count()).select_from(WorkflowExecution))
        assert stored is not None
        assert stored.submitted_text == message
        assert stored.tenant_id == tenant_id
        assert stored.requester_id == requester.id
        assert stored.workflow_execution_id == result.workflow.id
        assert stored.request_hash == canonical_json_hash(
            {
                "requester_id": str(requester.id),
                "schema_version": "service-desk-request-v1",
                "submitted_text": normalized,
            }
        )
        assert result.request.id == stored.id
        assert result.request.created is True
        assert result.workflow.created is True
        assert workflow_count == 1


def test_intake_same_key_and_normalized_hash_returns_existing_without_overwrite(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id)
        service = ServiceDeskIntakeService(session)
        first = service.accept_request(
            context=_context(tenant_id, requester.id),
            idempotency_key="same-key",
            submitted_text="  Cafe\u0301 CRM  ",
        )
        replay = service.accept_request(
            context=_context(tenant_id, requester.id),
            idempotency_key="same-key",
            submitted_text="Café CRM",
        )

        stored = session.get(ServiceDeskRequest, first.request.id)
        assert replay.request.id == first.request.id
        assert replay.workflow.id == first.workflow.id
        assert replay.request.created is False
        assert replay.workflow.created is False
        assert stored is not None
        assert stored.submitted_text == "  Cafe\u0301 CRM  "
        assert session.scalar(select(func.count()).select_from(ServiceDeskRequest)) == 1
        assert session.scalar(select(func.count()).select_from(WorkflowExecution)) == 1


def test_workflow_in_transaction_api_leaves_commit_and_rollback_to_caller(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id)
        with pytest.raises(RuntimeError, match="force caller rollback"):
            with session.begin():
                workflow = WorkflowExecutionService(session).create_or_get_in_transaction(
                    context=_context(tenant_id, requester.id),
                    idempotency_key="caller-owns-transaction",
                    workflow_type="service_desk_request",
                    request_data={"submitted_text": "Unable to access CRM"},
                )
                assert workflow.created is True
                assert session.in_transaction()
                raise RuntimeError("force caller rollback")

        assert session.scalar(select(func.count()).select_from(WorkflowExecution)) == 0


def test_intake_same_key_different_hash_conflicts_without_changing_records(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id)
        service = ServiceDeskIntakeService(session)
        first = service.accept_request(
            context=_context(tenant_id, requester.id),
            idempotency_key="conflict-key",
            submitted_text="无法访问 CRM",
        )

        with pytest.raises(IdempotencyConflict):
            service.accept_request(
                context=_context(tenant_id, requester.id),
                idempotency_key="conflict-key",
                submitted_text="无法访问代码平台",
            )

        assert not session.in_transaction()
        stored = session.get(ServiceDeskRequest, first.request.id)
        assert stored is not None
        assert stored.submitted_text == "无法访问 CRM"
        assert session.scalar(select(func.count()).select_from(ServiceDeskRequest)) == 1
        assert session.scalar(select(func.count()).select_from(WorkflowExecution)) == 1


def test_intake_same_key_isolated_between_tenants(session_factory: sessionmaker[Session]) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    with session_factory() as session:
        requester_a = _seed_user(session, tenant_a)
        requester_b = _seed_user(session, tenant_b)
        service = ServiceDeskIntakeService(session)
        first = service.accept_request(
            context=_context(tenant_a, requester_a.id),
            idempotency_key="tenant-local-key",
            submitted_text="无法访问 CRM",
        )
        second = service.accept_request(
            context=_context(tenant_b, requester_b.id),
            idempotency_key="tenant-local-key",
            submitted_text="无法访问 CRM",
        )

        assert first.request.id != second.request.id
        assert first.workflow.id != second.workflow.id
        assert session.scalar(select(func.count()).select_from(ServiceDeskRequest)) == 2
        assert session.scalar(select(func.count()).select_from(WorkflowExecution)) == 2


@pytest.mark.parametrize("case", ["missing", "other_tenant", "disabled", "deleted"])
def test_repository_rejects_invalid_requester(
    session_factory: sessionmaker[Session], case: str
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        valid_requester = _seed_user(session, tenant_id)
        workflow = _create_workflow(session, tenant_id, valid_requester.id, key=f"run-{case}")
        requester_id = uuid4()
        if case != "missing":
            _seed_user(
                session,
                uuid4() if case == "other_tenant" else tenant_id,
                status=UserStatus.DISABLED if case == "disabled" else UserStatus.ACTIVE,
                deleted_at=datetime.now(UTC) if case == "deleted" else None,
            )
            invalid_user = session.scalar(select(User).where(User.id != valid_requester.id))
            assert invalid_user is not None
            requester_id = invalid_user.id
        session.rollback()

        with pytest.raises(WorkflowRequesterInvalid):
            with session.begin():
                ServiceDeskRequestRepository(session, tenant_id).create(
                    requester_id=requester_id,
                    workflow_execution_id=workflow.id,
                    submitted_text="Unable to access CRM",
                    request_hash="a" * 64,
                )

        assert session.scalar(select(ServiceDeskRequest)) is None


def test_repository_rejects_workflow_from_another_tenant(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    with session_factory() as session:
        requester_a = _seed_user(session, tenant_a)
        requester_b = _seed_user(session, tenant_b)
        workflow_a = _create_workflow(session, tenant_a, requester_a.id, key="parent-a")

        with pytest.raises(WorkflowExecutionNotFound):
            with session.begin():
                ServiceDeskRequestRepository(session, tenant_b).create(
                    requester_id=requester_b.id,
                    workflow_execution_id=workflow_a.id,
                    submitted_text="Unable to access CRM",
                    request_hash="b" * 64,
                )

        assert session.scalar(select(ServiceDeskRequest)) is None


def test_repository_reads_are_tenant_scoped(session_factory: sessionmaker[Session]) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_a)
        result = ServiceDeskIntakeService(session).accept_request(
            context=_context(tenant_a, requester.id),
            idempotency_key="read-scope",
            submitted_text="Unable to access CRM",
        )

        assert ServiceDeskRequestRepository(session, tenant_a).get(result.request.id) is not None
        assert ServiceDeskRequestRepository(session, tenant_b).get(result.request.id) is None


def test_database_rejects_cross_tenant_requester_and_workflow_foreign_keys(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    with session_factory() as session:
        requester_a = _seed_user(session, tenant_a)
        requester_b = _seed_user(session, tenant_b)
        workflow_a = _create_workflow(session, tenant_a, requester_a.id, key="fk-parent-a")
        workflow_b = _create_workflow(session, tenant_b, requester_b.id, key="fk-parent-b")

        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    ServiceDeskRequest(
                        id=uuid4(),
                        tenant_id=tenant_b,
                        requester_id=requester_a.id,
                        workflow_execution_id=workflow_b.id,
                        submitted_text="Cross-tenant requester",
                        request_hash="c" * 64,
                    )
                )
                session.flush()
        session.rollback()

        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    ServiceDeskRequest(
                        id=uuid4(),
                        tenant_id=tenant_b,
                        requester_id=requester_b.id,
                        workflow_execution_id=workflow_a.id,
                        submitted_text="Cross-tenant workflow",
                        request_hash="d" * 64,
                    )
                )
                session.flush()
        session.rollback()
        assert session.scalar(select(ServiceDeskRequest)) is None


def test_database_allows_only_one_request_per_workflow(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id)
        workflow = _create_workflow(session, tenant_id, requester.id, key="unique-workflow")
        with session.begin():
            ServiceDeskRequestRepository(session, tenant_id).create(
                requester_id=requester.id,
                workflow_execution_id=workflow.id,
                submitted_text="First request",
                request_hash="e" * 64,
            )

        with pytest.raises(IntegrityError):
            with session.begin():
                ServiceDeskRequestRepository(session, tenant_id).create(
                    requester_id=requester.id,
                    workflow_execution_id=workflow.id,
                    submitted_text="Second request",
                    request_hash="f" * 64,
                )
        assert session.scalar(select(func.count()).select_from(ServiceDeskRequest)) == 1


@pytest.mark.parametrize("submitted_text", ["", " " * 4001, "x" * 4001])
def test_database_rejects_empty_or_oversized_submitted_text(
    session_factory: sessionmaker[Session], submitted_text: str
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id)
        workflow = _create_workflow(session, tenant_id, requester.id, key="invalid-db-text")
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    ServiceDeskRequest(
                        id=uuid4(),
                        tenant_id=tenant_id,
                        requester_id=requester.id,
                        workflow_execution_id=workflow.id,
                        submitted_text=submitted_text,
                        request_hash="a" * 64,
                    )
                )
                session.flush()


def test_database_rejects_non_sha256_length_request_hash(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id)
        workflow = _create_workflow(session, tenant_id, requester.id, key="invalid-db-hash")
        with pytest.raises(IntegrityError):
            with session.begin():
                session.add(
                    ServiceDeskRequest(
                        id=uuid4(),
                        tenant_id=tenant_id,
                        requester_id=requester.id,
                        workflow_execution_id=workflow.id,
                        submitted_text="Unable to access CRM",
                        request_hash="short",
                    )
                )
                session.flush()


def test_intake_request_insert_failure_rolls_back_workflow_and_keeps_session_usable(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id)
        requester_id = requester.id

        def fail_insert(_mapper, _connection, _target) -> None:
            raise RuntimeError("injected request insert failure")

        event.listen(ServiceDeskRequest, "before_insert", fail_insert)
        try:
            with pytest.raises(RuntimeError, match="injected request insert failure"):
                ServiceDeskIntakeService(session).accept_request(
                    context=_context(tenant_id, requester_id),
                    idempotency_key="request-fail",
                    submitted_text="Unable to access CRM",
                )
        finally:
            event.remove(ServiceDeskRequest, "before_insert", fail_insert)

        assert not session.in_transaction()
        assert session.scalar(select(func.count()).select_from(WorkflowExecution)) == 0
        assert session.scalar(select(func.count()).select_from(ServiceDeskRequest)) == 0
        session.rollback()
        accepted = ServiceDeskIntakeService(session).accept_request(
            context=_context(tenant_id, requester_id),
            idempotency_key="request-reuse",
            submitted_text="Unable to access CRM",
        )
        assert accepted.request.created is True


def test_intake_workflow_insert_failure_leaves_no_request(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id)

        def fail_insert(_mapper, _connection, _target) -> None:
            raise RuntimeError("injected workflow insert failure")

        event.listen(WorkflowExecution, "before_insert", fail_insert)
        try:
            with pytest.raises(RuntimeError, match="injected workflow insert failure"):
                ServiceDeskIntakeService(session).accept_request(
                    context=_context(tenant_id, requester.id),
                    idempotency_key="workflow-fail",
                    submitted_text="Unable to access CRM",
                )
        finally:
            event.remove(WorkflowExecution, "before_insert", fail_insert)

        assert not session.in_transaction()
        assert session.scalar(select(func.count()).select_from(WorkflowExecution)) == 0
        assert session.scalar(select(func.count()).select_from(ServiceDeskRequest)) == 0


def test_intake_requires_clean_session_and_rejects_missing_actor(
    session_factory: sessionmaker[Session],
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id)
        session.execute(select(1))
        with pytest.raises(RuntimeError, match="without an active transaction"):
            ServiceDeskIntakeService(session).accept_request(
                context=_context(tenant_id, requester.id),
                idempotency_key="active-session",
                submitted_text="Unable to access CRM",
            )
        session.rollback()

        with pytest.raises(WorkflowRequesterInvalid):
            ServiceDeskIntakeService(session).accept_request(
                context=_context(tenant_id, None),
                idempotency_key="missing-actor",
                submitted_text="Unable to access CRM",
            )


@pytest.mark.parametrize("message", ["", "  \n  ", "x" * 4001])
def test_intake_rejects_empty_or_oversized_message(
    session_factory: sessionmaker[Session], message: str
) -> None:
    tenant_id = uuid4()
    with session_factory() as session:
        requester = _seed_user(session, tenant_id)
        with pytest.raises(ValueError):
            ServiceDeskIntakeService(session).accept_request(
                context=_context(tenant_id, requester.id),
                idempotency_key="invalid-input",
                submitted_text=message,
            )
        assert session.scalar(select(WorkflowExecution)) is None
        assert session.scalar(select(ServiceDeskRequest)) is None
