"""PostgreSQL concurrency tests; require a local, explicitly named disposable test database."""

from __future__ import annotations

import os
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from app.db.models import ToolExecution, User, WorkflowExecution
from app.db.models.enums import ToolExecutionStatus
from app.security.tenant import TenantContext
from app.services.exceptions import IdempotencyConflict
from app.services.tool_execution import ToolExecutionService
from sqlalchemy import create_engine, delete, func, inspect, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

POSTGRES_URL_ENV = "OPSPILOT_TEST_POSTGRES_URL"


@pytest.fixture(scope="module")
def postgres_engine() -> Generator[Engine, None, None]:
    database_url = os.environ.get(POSTGRES_URL_ENV)
    if not database_url:
        pytest.skip(f"{POSTGRES_URL_ENV} is not configured")
    url = make_url(database_url)
    if url.get_backend_name() != "postgresql":
        pytest.fail(f"{POSTGRES_URL_ENV} must use PostgreSQL")
    if url.host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("PostgreSQL concurrency tests only accept a local test database")
    if not url.database or not url.database.endswith("_test"):
        pytest.fail("PostgreSQL concurrency tests require a database name ending in _test")

    engine = create_engine(database_url, pool_size=4, max_overflow=0)
    required_tables = {"users", "workflow_executions", "tool_executions"}
    with engine.connect() as connection:
        inspector = inspect(connection)
        present_tables = set(inspector.get_table_names())
        if not required_tables.issubset(present_tables):
            engine.dispose()
            pytest.fail(
                "The explicit PostgreSQL test database must already have the 0002 schema; "
                "this test will not run migrations or create tables"
            )
        unique_names = {
            constraint["name"] for constraint in inspector.get_unique_constraints("tool_executions")
        }
        if "uq_tool_executions_tenant_tool_idempotency" not in unique_names:
            engine.dispose()
            pytest.fail("The PostgreSQL test database is missing the 2C.1 tenant idempotency key")
        composite_fks = {
            tuple(foreign_key["constrained_columns"])
            for foreign_key in inspector.get_foreign_keys("tool_executions")
        }
        if ("execution_id", "tenant_id") not in composite_fks:
            engine.dispose()
            pytest.fail("The PostgreSQL test database is missing the 2C.1 composite tenant FK")
    yield engine
    engine.dispose()


def _seed_execution(session: Session, tenant_id: UUID) -> tuple[UUID, UUID]:
    suffix = uuid4().hex
    user = User(
        tenant_id=tenant_id,
        email=f"postgres-{suffix}@example.test",
        display_name="PostgreSQL concurrency test",
    )
    execution = WorkflowExecution(
        tenant_id=tenant_id,
        requester=user,
        graph_thread_id=f"postgres-{suffix}",
        idempotency_key=f"run-{suffix}",
        request_hash=f"hash-{suffix}",
    )
    session.add(execution)
    user_id, execution_id = user.id, execution.id
    session.commit()
    return user_id, execution_id


def _cleanup(engine: Engine, tenant_id: UUID, user_id: UUID, execution_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        session.execute(
            delete(ToolExecution).where(
                ToolExecution.tenant_id == tenant_id,
                ToolExecution.execution_id == execution_id,
            )
        )
        session.execute(
            delete(WorkflowExecution).where(
                WorkflowExecution.id == execution_id,
                WorkflowExecution.tenant_id == tenant_id,
            )
        )
        session.execute(delete(User).where(User.id == user_id, User.tenant_id == tenant_id))


def _register(engine: Engine, tenant_id: UUID, execution_id: UUID, parameters: dict[str, object]):
    with Session(engine) as session:
        return ToolExecutionService(session).register_or_get(
            context=TenantContext(tenant_id, None, "development_config"),
            execution_id=execution_id,
            tool_name="query_asset",
            idempotency_key="concurrent-tool-key",
            parameters=parameters,
            operation_version="v1",
        )


def test_postgres_concurrent_same_hash_creates_one_row(postgres_engine: Engine) -> None:
    tenant_id = uuid4()
    user_id = None
    execution_id = None
    try:
        with Session(postgres_engine) as session:
            user_id, execution_id = _seed_execution(session, tenant_id)
        barrier = Barrier(2)

        def worker():
            barrier.wait(timeout=10.0)
            return _register(postgres_engine, tenant_id, execution_id, {"asset_id": "srv-1"})

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker), pool.submit(worker)]
            first, second = [future.result() for future in futures]
        assert first.id == second.id
        assert first.status is second.status is ToolExecutionStatus.STARTED
        assert sorted([first.created, second.created]) == [False, True]
        with Session(postgres_engine) as session:
            count = session.scalar(
                select(func.count())
                .select_from(ToolExecution)
                .where(
                    ToolExecution.tenant_id == tenant_id,
                    ToolExecution.tool_name == "query_asset",
                    ToolExecution.idempotency_key == "concurrent-tool-key",
                )
            )
        assert count == 1
    finally:
        if user_id is not None and execution_id is not None:
            _cleanup(postgres_engine, tenant_id, user_id, execution_id)


def test_postgres_concurrent_different_hash_has_one_winner(postgres_engine: Engine) -> None:
    tenant_id = uuid4()
    user_id = None
    execution_id = None
    try:
        with Session(postgres_engine) as session:
            user_id, execution_id = _seed_execution(session, tenant_id)
        barrier = Barrier(2)

        def worker(asset_id: str):
            barrier.wait(timeout=10.0)
            try:
                return _register(postgres_engine, tenant_id, execution_id, {"asset_id": asset_id})
            except IdempotencyConflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker, "srv-1"), pool.submit(worker, "srv-2")]
            results = [future.result() for future in futures]
        assert sum(result == "conflict" for result in results) == 1
        assert sum(result != "conflict" for result in results) == 1
        with Session(postgres_engine) as session:
            count = session.scalar(
                select(func.count())
                .select_from(ToolExecution)
                .where(
                    ToolExecution.tenant_id == tenant_id,
                    ToolExecution.tool_name == "query_asset",
                    ToolExecution.idempotency_key == "concurrent-tool-key",
                )
            )
        assert count == 1
    finally:
        if user_id is not None and execution_id is not None:
            _cleanup(postgres_engine, tenant_id, user_id, execution_id)
