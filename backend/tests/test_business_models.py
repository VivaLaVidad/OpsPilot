import importlib.util
import re
from collections.abc import Generator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic.autogenerate import produce_migrations
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from app.db.base import Base
from app.db.models import (
    AuditLog,
    Department,
    KnowledgeChunk,
    Ticket,
    TicketPriority,
    TicketStatus,
    ToolExecution,
    ToolExecutionStatus,
    User,
    WorkflowExecution,
)
from app.repositories.tool_execution import ToolExecutionRepository
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.security.tenant import TenantContext
from app.services.exceptions import (
    IdempotencyConflict,
    InvalidToolExecutionTransition,
    ToolExecutionNotFound,
    WorkflowExecutionNotFound,
)
from app.services.tool_execution import ToolExecutionService, canonical_request_hash
from sqlalchemy import Enum, create_engine, delete, event, func, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, configure_mappers
from sqlalchemy.orm.exc import StaleDataError


@pytest.fixture
def db_engine() -> Generator[Engine, None, None]:
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection: object, _record: object) -> None:
        cursor = connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def create_workflow_execution(
    session: Session, tenant_id: UUID, *, suffix: str
) -> WorkflowExecution:
    requester = User(
        tenant_id=tenant_id,
        email=f"{suffix}@example.test",
        display_name=f"Requester {suffix}",
    )
    execution = WorkflowExecution(
        tenant_id=tenant_id,
        requester=requester,
        graph_thread_id=f"thread-{suffix}",
        idempotency_key=f"run-{suffix}",
        request_hash=f"hash-{suffix}",
    )
    session.add(execution)
    session.flush()
    return execution


def create_tool_execution(
    tenant_id: UUID,
    execution: WorkflowExecution,
    *,
    tool_name: str = "query_asset",
    idempotency_key: str = "tool-key",
) -> ToolExecution:
    return ToolExecution(
        tenant_id=tenant_id,
        execution_id=execution.id,
        tool_name=tool_name,
        idempotency_key=idempotency_key,
        request_hash="request-hash",
    )


def test_all_models_map_and_create_expected_schema(db_engine: Engine) -> None:
    configure_mappers()
    table_names = set(inspect(db_engine).get_table_names())
    expected = {
        "departments",
        "users",
        "roles",
        "permissions",
        "user_roles",
        "role_permissions",
        "knowledge_documents",
        "knowledge_chunks",
        "tickets",
        "ticket_messages",
        "ticket_assignments",
        "workflow_executions",
        "workflow_checkpoints",
        "approval_requests",
        "tool_executions",
        "outbox_events",
        "audit_logs",
        "service_desk_requests",
    }
    assert table_names == expected
    assert KnowledgeChunk.__table__.c.embedding.type.dim is None


def test_alembic_autogenerate_sees_models_and_revision_chain() -> None:
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        migration = produce_migrations(context, Base.metadata)
    generated_tables = {operation.table_name for operation in migration.upgrade_ops.ops}
    assert generated_tables == set(Base.metadata.tables)

    config = Config("alembic.ini")
    script = ScriptDirectory.from_config(config)
    revision = script.get_revision("0002_core_business_models")
    assert revision is not None
    assert revision.down_revision == "0001_enable_vector"
    next_revision = script.get_revision("0003_service_desk_request")
    assert next_revision is not None
    assert next_revision.down_revision == "0002_core_business_models"
    current_revision = script.get_revision("0004_service_desk_outcomes_and_ticket_scope")
    assert current_revision is not None
    assert current_revision.down_revision == "0003_service_desk_request"
    engine.dispose()


def test_revisions_0002_through_0004_match_metadata_on_sqlite_only() -> None:
    """Compare migration DDL to metadata without claiming PostgreSQL integration."""
    engine = create_engine("sqlite://")
    spec = importlib.util.spec_from_file_location(
        "revision_0002",
        Path("backend/migrations/versions/0002_core_business_models.py"),
    )
    assert spec is not None and spec.loader is not None
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    next_spec = importlib.util.spec_from_file_location(
        "revision_0003",
        Path("backend/migrations/versions/0003_service_desk_request.py"),
    )
    assert next_spec is not None and next_spec.loader is not None
    next_revision = importlib.util.module_from_spec(next_spec)
    next_spec.loader.exec_module(next_revision)
    final_spec = importlib.util.spec_from_file_location(
        "revision_0004",
        Path("backend/migrations/versions/0004_service_desk_outcomes_and_ticket_scope.py"),
    )
    assert final_spec is not None and final_spec.loader is not None
    final_revision = importlib.util.module_from_spec(final_spec)
    final_spec.loader.exec_module(final_revision)

    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            revision.upgrade()
            next_revision.upgrade()
            final_revision.upgrade()

    inspector = inspect(engine)
    assert set(inspector.get_table_names()) == set(Base.metadata.tables)
    for table_name, table in Base.metadata.tables.items():
        assert {column["name"] for column in inspector.get_columns(table_name)} == set(
            table.columns.keys()
        )
        expected_indexes = {
            (index.name, tuple(column.name for column in index.columns)) for index in table.indexes
        }
        actual_indexes = {
            (index["name"], tuple(index["column_names"]))
            for index in inspector.get_indexes(table_name)
        }
        assert actual_indexes == expected_indexes

        expected_unique = {
            (constraint.name, tuple(column.name for column in constraint.columns))
            for constraint in table.constraints
            if constraint.__class__.__name__ == "UniqueConstraint"
        }
        actual_unique = {
            (constraint["name"], tuple(constraint["column_names"]))
            for constraint in inspector.get_unique_constraints(table_name)
        }
        assert actual_unique == expected_unique

        expected_foreign_keys = {
            (
                tuple(element.parent.name for element in constraint.elements),
                tuple(element.target_fullname.split(".")[0] for element in constraint.elements),
                tuple(element.target_fullname.split(".")[1] for element in constraint.elements),
                str(constraint.ondelete).upper(),
            )
            for constraint in table.foreign_key_constraints
        }
        actual_foreign_keys = {
            (
                tuple(constraint["constrained_columns"]),
                tuple(constraint["referred_table"] for _ in constraint["constrained_columns"]),
                tuple(constraint["referred_columns"]),
                str((constraint.get("options") or {}).get("ondelete", "")).upper(),
            )
            for constraint in inspector.get_foreign_keys(table_name)
        }
        assert actual_foreign_keys == expected_foreign_keys

        expected_check_names = {
            constraint.name
            for constraint in table.constraints
            if constraint.__class__.__name__ == "CheckConstraint"
        }
        actual_checks = inspector.get_check_constraints(table_name)
        assert {constraint["name"] for constraint in actual_checks} == expected_check_names

        for column in table.columns:
            if isinstance(column.type, Enum) and column.type.create_constraint:
                expected_values = set(column.type.enums or [])
                expected_name = f"ck_{table_name}_{column.type.name}"
                actual_check = next(
                    check for check in actual_checks if check["name"] == expected_name
                )
                assert set(re.findall(r"'([^']*)'", actual_check["sqltext"])) == expected_values

    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            final_revision.downgrade()
            next_revision.downgrade()
            revision.downgrade()
    assert inspect(engine).get_table_names() == []
    engine.dispose()


def test_ticket_idempotency_and_database_foreign_key_constraints(db_engine: Engine) -> None:
    tenant_id = uuid4()
    department = Department(tenant_id=tenant_id, name="IT")
    user = User(
        tenant_id=tenant_id,
        department=department,
        email="engineer@example.test",
        display_name="Engineer",
    )
    with Session(db_engine) as session:
        session.add_all([department, user])
        session.flush()
        first = Ticket(
            tenant_id=tenant_id,
            requester=user,
            department=department,
            category="database",
            summary="Database unavailable",
            description="Connection refused",
            priority=TicketPriority.HIGH,
            status=TicketStatus.OPEN,
            idempotency_key="request-1",
            request_hash="hash-1",
        )
        session.add(first)
        session.commit()

        duplicate = Ticket(
            tenant_id=tenant_id,
            requester=user,
            department=department,
            category="database",
            summary="Database unavailable again",
            description="Connection refused",
            idempotency_key="request-1",
            request_hash="hash-1",
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        invalid_fk = Ticket(
            tenant_id=tenant_id,
            requester_id=uuid4(),
            department_id=department.id,
            category="database",
            summary="Invalid requester",
            description="Must fail",
            idempotency_key="request-2",
            request_hash="hash-2",
        )
        session.add(invalid_fk)
        with pytest.raises(IntegrityError):
            session.commit()


def test_ticket_composite_foreign_keys_reject_cross_tenant_requester_and_department(
    db_engine: Engine,
) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    department_a_id, department_b_id = uuid4(), uuid4()
    user_a_id, user_b_id = uuid4(), uuid4()
    department_a = Department(id=department_a_id, tenant_id=tenant_a, name="IT A")
    department_b = Department(id=department_b_id, tenant_id=tenant_b, name="IT B")
    user_a = User(
        id=user_a_id,
        tenant_id=tenant_a,
        department=department_a,
        email="tenant-a@example.test",
        display_name="A",
    )
    user_b = User(
        id=user_b_id,
        tenant_id=tenant_b,
        department=department_b,
        email="tenant-b@example.test",
        display_name="B",
    )
    with Session(db_engine) as session:
        session.add_all([department_a, department_b, user_a, user_b])
        session.flush()
        invalid_requester = Ticket(
            tenant_id=tenant_a,
            requester_id=user_b.id,
            department_id=department_a.id,
            category="access",
            summary="Cross-tenant requester",
            description="Must be rejected",
            idempotency_key="cross-requester",
            request_hash="hash-a",
        )
        session.add(invalid_requester)
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()

    with Session(db_engine) as session:
        department_a = Department(id=department_a_id, tenant_id=tenant_a, name="IT A")
        department_b = Department(id=department_b_id, tenant_id=tenant_b, name="IT B")
        user_a = User(
            id=user_a_id,
            tenant_id=tenant_a,
            email="tenant-a@example.test",
            display_name="A",
        )
        user_b = User(
            id=user_b_id,
            tenant_id=tenant_b,
            email="tenant-b@example.test",
            display_name="B",
        )
        session.add_all([department_a, department_b, user_a, user_b])
        session.flush()
        invalid_department = Ticket(
            tenant_id=tenant_a,
            requester_id=user_a_id,
            department_id=department_b_id,
            category="access",
            summary="Cross-tenant department",
            description="Must be rejected",
            idempotency_key="cross-department",
            request_hash="hash-b",
        )
        session.add(invalid_department)
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()


def test_tool_execution_rejects_duplicate_key_within_tenant(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution = create_workflow_execution(session, tenant_id, suffix="same-tenant")
        session.add(create_tool_execution(tenant_id, execution))
        session.flush()
        session.add(create_tool_execution(tenant_id, execution))
        with pytest.raises(IntegrityError):
            session.flush()


def test_tool_execution_allows_same_key_across_tenants(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        tenant_a, tenant_b = uuid4(), uuid4()
        execution_a = create_workflow_execution(session, tenant_a, suffix="tenant-a")
        execution_b = create_workflow_execution(session, tenant_b, suffix="tenant-b")
        session.add_all(
            [
                create_tool_execution(tenant_a, execution_a),
                create_tool_execution(tenant_b, execution_b),
            ]
        )
        session.flush()


def test_tool_execution_allows_same_tenant_key_for_different_tools(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution = create_workflow_execution(session, tenant_id, suffix="different-tools")
        session.add_all(
            [
                create_tool_execution(tenant_id, execution, tool_name="query_asset"),
                create_tool_execution(tenant_id, execution, tool_name="check_service_status"),
            ]
        )
        session.flush()


def test_tool_execution_requires_matching_workflow_tenant(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution = create_workflow_execution(session, tenant_id, suffix="matching-parent")
        session.add(create_tool_execution(uuid4(), execution))
        with pytest.raises(IntegrityError):
            session.flush()


def test_tool_execution_requires_existing_workflow(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        session.add(
            ToolExecution(
                tenant_id=uuid4(),
                execution_id=uuid4(),
                tool_name="query_asset",
                idempotency_key="missing-parent",
                request_hash="request-hash",
            )
        )
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()


def test_version_column_rejects_stale_ticket_update(db_engine: Engine) -> None:
    tenant_id = uuid4()
    department = Department(tenant_id=tenant_id, name="IT")
    user = User(
        tenant_id=tenant_id,
        department=department,
        email="owner@example.test",
        display_name="Owner",
    )
    ticket = Ticket(
        tenant_id=tenant_id,
        requester=user,
        department=department,
        category="access",
        summary="Access request",
        description="Need access",
        idempotency_key="versioned-ticket",
        request_hash="hash",
    )
    with Session(db_engine) as session:
        session.add(ticket)
        session.commit()
        ticket_id = ticket.id

    with Session(db_engine) as first, Session(db_engine) as second:
        first_ticket = first.get(Ticket, ticket_id)
        second_ticket = second.get(Ticket, ticket_id)
        assert first_ticket is not None and second_ticket is not None
        first_ticket.summary = "Changed by first writer"
        first.commit()
        second_ticket.summary = "Changed by stale writer"
        with pytest.raises(StaleDataError):
            second.commit()


def test_audit_log_rejects_updates(db_engine: Engine) -> None:
    row = AuditLog(
        tenant_id=uuid4(),
        action="ticket.updated",
        resource_type="ticket",
        resource_id=uuid4(),
    )
    with Session(db_engine) as session:
        session.add(row)
        session.commit()
        row.action = "tampered"
        with pytest.raises(ValueError, match="append-only"):
            session.commit()


def test_audit_log_rejects_bulk_delete(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        with pytest.raises(ValueError, match="append-only"):
            session.execute(delete(AuditLog))


def _tenant_context(tenant_id: UUID) -> TenantContext:
    return TenantContext(tenant_id, None, "development_config")


def _create_committed_execution(session: Session, tenant_id: UUID, suffix: str) -> UUID:
    execution = create_workflow_execution(session, tenant_id, suffix=suffix)
    execution_id = execution.id
    session.commit()
    return execution_id


def _register_tool(
    session: Session,
    tenant_id: UUID,
    execution_id: UUID,
    *,
    tool_name: str = "query_asset",
    key: str = "tool-request-1",
    parameters: dict[str, object] | None = None,
):
    return ToolExecutionService(session).register_or_get(
        context=_tenant_context(tenant_id),
        execution_id=execution_id,
        tool_name=tool_name,
        idempotency_key=key,
        parameters=parameters or {"asset_id": "srv-1"},
        operation_version="v1",
    )


def test_canonical_request_hash_is_stable_for_mapping_order() -> None:
    execution_id = uuid4()
    first = canonical_request_hash(
        execution_id=execution_id,
        tool_name="query_asset",
        parameters={"asset_id": "srv-1", "include": {"owner": True, "status": False}},
        operation_version="v1",
    )
    second = canonical_request_hash(
        execution_id=execution_id,
        tool_name="query_asset",
        parameters={"include": {"status": False, "owner": True}, "asset_id": "srv-1"},
        operation_version="v1",
    )
    assert first == second
    assert len(first) == 64


def test_canonical_request_hash_distinguishes_semantic_inputs() -> None:
    execution_id = uuid4()
    first = canonical_request_hash(
        execution_id=execution_id,
        tool_name="query_asset",
        parameters={"asset_id": "srv-1"},
        operation_version="v1",
    )
    changed = canonical_request_hash(
        execution_id=execution_id,
        tool_name="query_asset",
        parameters={"asset_id": "srv-2"},
        operation_version="v1",
    )
    assert first != changed


def test_canonical_request_hash_includes_operation_version() -> None:
    execution_id = uuid4()
    first = canonical_request_hash(
        execution_id=execution_id,
        tool_name="query_asset",
        parameters={"asset_id": "srv-1"},
        operation_version="v1",
    )
    second = canonical_request_hash(
        execution_id=execution_id,
        tool_name="query_asset",
        parameters={"asset_id": "srv-1"},
        operation_version="v2",
    )
    assert first != second


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), object()])
def test_canonical_request_hash_rejects_non_json_values(invalid: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        canonical_request_hash(
            execution_id=uuid4(),
            tool_name="query_asset",
            parameters={"value": invalid},
            operation_version="v1",
        )


def test_service_first_request_creates_started_execution(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, "first-tool-call")
        receipt = _register_tool(session, tenant_id, execution_id)
        assert receipt.created is True
        assert receipt.status is ToolExecutionStatus.STARTED
        assert session.scalar(select(ToolExecution.id)) == receipt.id


def test_service_same_key_and_hash_returns_existing_execution(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, "same-tool-call")
        first = _register_tool(session, tenant_id, execution_id)
        second = _register_tool(session, tenant_id, execution_id)
        assert second.id == first.id
        assert second.created is False
        assert second.status is ToolExecutionStatus.STARTED
        assert session.scalar(select(func.count()).select_from(ToolExecution)) == 1


def test_service_same_key_and_different_hash_conflicts(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, "hash-conflict")
        _register_tool(session, tenant_id, execution_id)
        with pytest.raises(IdempotencyConflict):
            _register_tool(session, tenant_id, execution_id, parameters={"asset_id": "srv-2"})
        assert session.scalar(select(func.count()).select_from(ToolExecution)) == 1


@pytest.mark.parametrize(
    ("status", "result", "error_code"),
    [
        (ToolExecutionStatus.SUCCEEDED, {"asset_id": "srv-1"}, None),
        (ToolExecutionStatus.FAILED, None, "TOOL_FAILED"),
        (ToolExecutionStatus.UNKNOWN, None, "OUTCOME_UNKNOWN"),
    ],
)
def test_duplicate_request_returns_existing_terminal_status(
    db_engine: Engine,
    status: ToolExecutionStatus,
    result: dict[str, object] | None,
    error_code: str | None,
) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, f"repeat-{status.value}")
        first = _register_tool(session, tenant_id, execution_id)
        service = ToolExecutionService(session)
        service.record_outcome(
            context=_tenant_context(tenant_id),
            execution_id=execution_id,
            tool_name="query_asset",
            idempotency_key="tool-request-1",
            status=status,
            result=result,
            error_code=error_code,
        )
        repeated = _register_tool(session, tenant_id, execution_id)
        assert repeated.id == first.id
        assert repeated.status is status
        assert repeated.created is False


def test_service_idempotency_key_cannot_be_reused_for_another_execution(
    db_engine: Engine,
) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        first_execution = _create_committed_execution(session, tenant_id, "key-owner-a")
        second_execution = _create_committed_execution(session, tenant_id, "key-owner-b")
        _register_tool(session, tenant_id, first_execution)
        with pytest.raises(IdempotencyConflict):
            _register_tool(session, tenant_id, second_execution)


def test_service_same_key_is_independent_across_tenants(db_engine: Engine) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    with Session(db_engine) as session:
        execution_a = _create_committed_execution(session, tenant_a, "tenant-call-a")
        execution_b = _create_committed_execution(session, tenant_b, "tenant-call-b")
        receipt_a = _register_tool(session, tenant_a, execution_a)
        receipt_b = _register_tool(session, tenant_b, execution_b)
        assert receipt_a.id != receipt_b.id


def test_service_same_key_is_independent_across_tools(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, "different-tool-call")
        first = _register_tool(session, tenant_id, execution_id)
        second = _register_tool(session, tenant_id, execution_id, tool_name="check_service_status")
        assert first.id != second.id


def test_service_rejects_parent_execution_from_another_tenant(db_engine: Engine) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_a, "foreign-parent")
        with pytest.raises(WorkflowExecutionNotFound):
            _register_tool(session, tenant_b, execution_id)
        assert session.scalar(select(func.count()).select_from(ToolExecution)) == 0


def test_service_rejects_missing_parent_execution(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        with pytest.raises(WorkflowExecutionNotFound):
            _register_tool(session, uuid4(), uuid4())
        assert session.scalar(select(func.count()).select_from(ToolExecution)) == 0


@pytest.mark.parametrize(
    "target_status",
    [ToolExecutionStatus.SUCCEEDED, ToolExecutionStatus.FAILED, ToolExecutionStatus.UNKNOWN],
)
def test_service_records_allowed_terminal_outcome(
    db_engine: Engine, target_status: ToolExecutionStatus
) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, f"outcome-{target_status}")
        started = _register_tool(session, tenant_id, execution_id)
        outcome = ToolExecutionService(session).record_outcome(
            context=_tenant_context(tenant_id),
            execution_id=execution_id,
            tool_name="query_asset",
            idempotency_key="tool-request-1",
            status=target_status,
            result=(
                {"asset_id": "srv-1"} if target_status is ToolExecutionStatus.SUCCEEDED else None
            ),
            error_code="TOOL_FAILED" if target_status is ToolExecutionStatus.FAILED else None,
        )
        assert outcome.id == started.id
        assert outcome.status is target_status


def test_service_repeated_identical_terminal_outcome_is_idempotent(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, "same-outcome")
        _register_tool(session, tenant_id, execution_id)
        service = ToolExecutionService(session)
        kwargs = {
            "context": _tenant_context(tenant_id),
            "execution_id": execution_id,
            "tool_name": "query_asset",
            "idempotency_key": "tool-request-1",
            "status": ToolExecutionStatus.SUCCEEDED,
            "result": {"asset_id": "srv-1"},
        }
        first = service.record_outcome(**kwargs)
        second = service.record_outcome(**kwargs)
        assert first.id == second.id
        assert second.status is ToolExecutionStatus.SUCCEEDED


def test_service_receipt_is_immutable_including_nested_result(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, "immutable-receipt")
        _register_tool(session, tenant_id, execution_id)
        receipt = ToolExecutionService(session).record_outcome(
            context=_tenant_context(tenant_id),
            execution_id=execution_id,
            tool_name="query_asset",
            idempotency_key="tool-request-1",
            status=ToolExecutionStatus.SUCCEEDED,
            result={"asset": {"tags": ["prod"]}},
        )
        assert receipt.result is not None
        with pytest.raises(TypeError):
            receipt.result["new"] = "value"  # type: ignore[index]
        with pytest.raises(AttributeError):
            receipt.result["asset"]["tags"].append("mutated")  # type: ignore[union-attr]


def test_service_rejects_transition_between_terminal_states(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, "terminal-conflict")
        _register_tool(session, tenant_id, execution_id)
        service = ToolExecutionService(session)
        common = {
            "context": _tenant_context(tenant_id),
            "execution_id": execution_id,
            "tool_name": "query_asset",
            "idempotency_key": "tool-request-1",
        }
        service.record_outcome(**common, status=ToolExecutionStatus.FAILED, error_code="FAILED")
        with pytest.raises(InvalidToolExecutionTransition):
            service.record_outcome(
                **common,
                status=ToolExecutionStatus.SUCCEEDED,
                result={"asset_id": "srv-1"},
            )


def test_service_rejects_changed_payload_for_same_terminal_status(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, "changed-result")
        _register_tool(session, tenant_id, execution_id)
        service = ToolExecutionService(session)
        common = {
            "context": _tenant_context(tenant_id),
            "execution_id": execution_id,
            "tool_name": "query_asset",
            "idempotency_key": "tool-request-1",
        }
        service.record_outcome(
            **common,
            status=ToolExecutionStatus.SUCCEEDED,
            result={"asset_id": "srv-1"},
        )
        with pytest.raises(InvalidToolExecutionTransition):
            service.record_outcome(
                **common,
                status=ToolExecutionStatus.SUCCEEDED,
                result={"asset_id": "srv-2"},
            )


def test_service_other_tenant_cannot_record_outcome(db_engine: Engine) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_a, "foreign-outcome")
        _register_tool(session, tenant_a, execution_id)
        with pytest.raises(ToolExecutionNotFound):
            ToolExecutionService(session).record_outcome(
                context=_tenant_context(tenant_b),
                execution_id=execution_id,
                tool_name="query_asset",
                idempotency_key="tool-request-1",
                status=ToolExecutionStatus.SUCCEEDED,
                result={"asset_id": "secret"},
            )
        assert session.scalar(select(ToolExecution.status)) is ToolExecutionStatus.STARTED


def test_service_rejects_session_with_existing_transaction(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, "existing-transaction")
        session.execute(select(WorkflowExecution.id))
        with pytest.raises(RuntimeError, match="active transaction"):
            _register_tool(session, tenant_id, execution_id)
        session.rollback()


def test_workflow_repository_scopes_get_and_lock_to_tenant(db_engine: Engine) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_a, "repo-parent-scope")
        assert WorkflowExecutionRepository(session, tenant_a).get(execution_id) is not None
        assert WorkflowExecutionRepository(session, tenant_b).get(execution_id) is None
        assert WorkflowExecutionRepository(session, tenant_b).get_for_update(execution_id) is None


def test_tool_repository_scopes_read_and_update_to_tenant(db_engine: Engine) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_a, "repo-tool-scope")
        receipt = _register_tool(session, tenant_a, execution_id)
        repository = ToolExecutionRepository(session, tenant_b)
        assert (
            repository.get_by_idempotency_key(
                tool_name="query_asset", idempotency_key="tool-request-1"
            )
            is None
        )
        assert repository.get_for_update(receipt.id) is None


def test_service_transaction_rolls_back_after_commit_failure(db_engine: Engine) -> None:
    tenant_id = uuid4()
    with Session(db_engine) as session:
        execution_id = _create_committed_execution(session, tenant_id, "rollback-tool")

        def fail_commit(_session: Session) -> None:
            raise RuntimeError("simulated commit failure")

        event.listen(session, "before_commit", fail_commit)
        with pytest.raises(RuntimeError, match="simulated commit failure"):
            _register_tool(session, tenant_id, execution_id)
        event.remove(session, "before_commit", fail_commit)
        session.rollback()

    with Session(db_engine) as verification_session:
        assert verification_session.scalar(select(func.count()).select_from(ToolExecution)) == 0
