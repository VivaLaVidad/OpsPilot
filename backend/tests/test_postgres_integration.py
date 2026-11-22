"""PostgreSQL integration and concurrency test suite for OpsPilot Milestone 2D.2.

Requires an explicitly configured, safe, disposable local PostgreSQL test database
via the OPSPILOT_TEST_POSTGRES_URL environment variable.

Safety invariant:
- Database host must be localhost / 127.0.0.1 / ::1
- Database name must end in _test
- Database dialect must be postgresql
- Tests NEVER run DDL (no create/drop database or tables, no migrations)
- All test-created data is strictly isolated by UUID tenant IDs and cleaned up in teardown
"""

from __future__ import annotations

import os
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from app.db.models import (
    Department,
    ServiceDeskRequest,
    Ticket,
    ToolExecution,
    User,
    WorkflowExecution,
)
from app.db.models.enums import (
    ServiceDeskOutcome,
    UserStatus,
    WorkflowExecutionStatus,
)
from app.repositories.service_desk_request import ServiceDeskRequestRepository
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.security.tenant import TenantContext
from app.services.exceptions import (
    ConcurrentExecutionUpdate,
    IdempotencyConflict,
    WorkflowExecutionNotFound,
)
from app.services.service_desk_intake import (
    ServiceDeskIntakeReceipt,
    ServiceDeskIntakeService,
)
from app.services.service_desk_result import (
    ServiceDeskCompletionService,
    ServiceDeskQueryService,
)
from app.services.ticket_fallback import (
    TicketFallbackReceipt,
    TicketFallbackService,
)
from sqlalchemy import create_engine, delete, func, inspect, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

POSTGRES_URL_ENV = "OPSPILOT_TEST_POSTGRES_URL"

EXPECTED_18_TABLES = {
    "departments",
    "users",
    "roles",
    "permissions",
    "user_roles",
    "role_permissions",
    "audit_logs",
    "tickets",
    "ticket_messages",
    "ticket_assignments",
    "workflow_executions",
    "workflow_checkpoints",
    "approval_requests",
    "tool_executions",
    "outbox_events",
    "knowledge_documents",
    "knowledge_chunks",
    "service_desk_requests",
}


@pytest.fixture(scope="module")
def postgres_engine() -> Generator[Engine, None, None]:
    database_url = os.environ.get(POSTGRES_URL_ENV)
    if not database_url:
        pytest.skip(f"{POSTGRES_URL_ENV} is not configured")
    url = make_url(database_url)
    if url.get_backend_name() != "postgresql":
        pytest.fail(f"{POSTGRES_URL_ENV} must use PostgreSQL backend")
    if url.host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("PostgreSQL integration tests only accept a local test database")
    if not url.database or not url.database.endswith("_test"):
        pytest.fail("PostgreSQL integration tests require a database name ending in _test")

    engine = create_engine(database_url, pool_size=8, max_overflow=0)
    with engine.connect() as connection:
        inspector = inspect(connection)
        present_tables = set(inspector.get_table_names())
        if not EXPECTED_18_TABLES.issubset(present_tables):
            missing = EXPECTED_18_TABLES - present_tables
            engine.dispose()
            pytest.fail(
                f"The PostgreSQL test database is missing migrated tables: {missing}. "
                "Tests will not run migrations or create tables automatically."
            )
    yield engine
    engine.dispose()


def _seed_tenant_fixtures(engine: Engine, tenant_id: UUID) -> tuple[UUID, UUID]:
    """Seed minimal active user and department for a tenant."""
    suffix = uuid4().hex[:8]
    user_id = uuid4()
    dept_id = uuid4()
    with Session(engine) as session, session.begin():
        dept = Department(
            id=dept_id,
            tenant_id=tenant_id,
            name=f"IT Support {suffix}",
        )
        user = User(
            id=user_id,
            tenant_id=tenant_id,
            email=f"user-{suffix}@example.test",
            display_name=f"Test User {suffix}",
            status=UserStatus.ACTIVE,
        )
        session.add(dept)
        session.add(user)
    return user_id, dept_id


def _cleanup_tenant(engine: Engine, tenant_id: UUID) -> None:
    """Safely delete all test data created under a specific tenant ID."""
    with Session(engine) as session, session.begin():
        session.execute(delete(ServiceDeskRequest).where(ServiceDeskRequest.tenant_id == tenant_id))
        session.execute(delete(ToolExecution).where(ToolExecution.tenant_id == tenant_id))
        session.execute(delete(WorkflowExecution).where(WorkflowExecution.tenant_id == tenant_id))
        session.execute(delete(Ticket).where(Ticket.tenant_id == tenant_id))
        session.execute(delete(User).where(User.tenant_id == tenant_id))
        session.execute(delete(Department).where(Department.tenant_id == tenant_id))


# =============================================================================
# Category A: Migration & Schema Verification
# =============================================================================


def test_postgres_schema_all_18_tables_exist(postgres_engine: Engine) -> None:
    with postgres_engine.connect() as connection:
        inspector = inspect(connection)
        tables = set(inspector.get_table_names())
        missing = EXPECTED_18_TABLES - tables
        assert not missing, f"Missing expected tables in PostgreSQL: {missing}"


def test_postgres_schema_composite_tenant_foreign_keys(postgres_engine: Engine) -> None:
    with postgres_engine.connect() as connection:
        inspector = inspect(connection)

        def assert_fk(
            table: str,
            constrained: tuple[str, ...],
            referred_table: str,
            referred_cols: tuple[str, ...],
            expected_ondelete: str = "RESTRICT",
        ) -> None:
            fks = inspector.get_foreign_keys(table)
            matching = [fk for fk in fks if tuple(fk.get("constrained_columns", [])) == constrained]
            assert matching, f"No FK on {table} matching {constrained}"
            fk = matching[0]
            assert fk.get("referred_table") == referred_table
            assert tuple(fk.get("referred_columns", [])) == referred_cols
            options = fk.get("options") or {}
            ondelete = options.get("ondelete")
            assert ondelete == expected_ondelete, (
                f"Expected {expected_ondelete} ondelete, got {ondelete}"
            )

        # 1. tool_executions -> workflow_executions (execution_id, tenant_id)
        assert_fk(
            "tool_executions",
            ("execution_id", "tenant_id"),
            "workflow_executions",
            ("id", "tenant_id"),
        )

        # 2. service_desk_requests composite FKs
        assert_fk(
            "service_desk_requests",
            ("requester_id", "tenant_id"),
            "users",
            ("id", "tenant_id"),
        )
        assert_fk(
            "service_desk_requests",
            ("workflow_execution_id", "tenant_id"),
            "workflow_executions",
            ("id", "tenant_id"),
        )
        assert_fk(
            "service_desk_requests",
            ("ticket_id", "tenant_id"),
            "tickets",
            ("id", "tenant_id"),
        )

        # 3. tickets composite FKs
        assert_fk("tickets", ("requester_id", "tenant_id"), "users", ("id", "tenant_id"))
        assert_fk("tickets", ("department_id", "tenant_id"), "departments", ("id", "tenant_id"))

        # 4. workflow_executions composite FK to tickets
        assert_fk(
            "workflow_executions",
            ("ticket_id", "tenant_id"),
            "tickets",
            ("id", "tenant_id"),
        )


def test_postgres_schema_unique_constraints(postgres_engine: Engine) -> None:
    with postgres_engine.connect() as connection:
        inspector = inspect(connection)

        # users (id, tenant_id)
        user_uqs = {tuple(uq["column_names"]) for uq in inspector.get_unique_constraints("users")}
        assert ("id", "tenant_id") in user_uqs

        # departments (id, tenant_id)
        dept_uqs = {
            tuple(uq["column_names"]) for uq in inspector.get_unique_constraints("departments")
        }
        assert ("id", "tenant_id") in dept_uqs

        # tickets (id, tenant_id) and (tenant_id, idempotency_key)
        ticket_uqs = {
            tuple(uq["column_names"]) for uq in inspector.get_unique_constraints("tickets")
        }
        assert ("id", "tenant_id") in ticket_uqs
        assert ("tenant_id", "idempotency_key") in ticket_uqs

        # workflow_executions (id, tenant_id) and (tenant_id, idempotency_key)
        we_uqs = {
            tuple(uq["column_names"])
            for uq in inspector.get_unique_constraints("workflow_executions")
        }
        assert ("id", "tenant_id") in we_uqs
        assert ("tenant_id", "idempotency_key") in we_uqs

        # tool_executions (tenant_id, tool_name, idempotency_key)
        te_uqs = {
            tuple(uq["column_names"]) for uq in inspector.get_unique_constraints("tool_executions")
        }
        assert ("tenant_id", "tool_name", "idempotency_key") in te_uqs

        # service_desk_requests (tenant_id, workflow_execution_id)
        sdr_uqs = {
            tuple(uq["column_names"])
            for uq in inspector.get_unique_constraints("service_desk_requests")
        }
        assert ("tenant_id", "workflow_execution_id") in sdr_uqs


def test_postgres_schema_check_constraints(postgres_engine: Engine) -> None:
    with postgres_engine.connect() as connection:
        inspector = inspect(connection)
        we_checks = {ck["name"] for ck in inspector.get_check_constraints("workflow_executions")}
        assert any("version_positive" in (name or "") for name in we_checks)

        sdr_checks = {ck["name"] for ck in inspector.get_check_constraints("service_desk_requests")}
        assert len(sdr_checks) >= 3


# =============================================================================
# Category B: Tenant Isolation Verification
# =============================================================================


def test_postgres_cross_tenant_fk_rejection(postgres_engine: Engine) -> None:
    """Verify PostgreSQL foreign key constraints reject cross-tenant references."""
    tenant_a = uuid4()
    tenant_b = uuid4()

    try:
        user_a, dept_a = _seed_tenant_fixtures(postgres_engine, tenant_a)
        user_b, dept_b = _seed_tenant_fixtures(postgres_engine, tenant_b)

        # Cross-tenant: Tenant A ticket referencing Tenant B user
        with pytest.raises(IntegrityError):
            with Session(postgres_engine) as session, session.begin():
                ticket = Ticket(
                    tenant_id=tenant_a,
                    requester_id=user_b,  # Tenant B user!
                    department_id=dept_a,
                    category="software_access",
                    summary="Cross-tenant test",
                    description="Should fail",
                    idempotency_key="cross-tenant-1",
                    request_hash="a" * 64,
                )
                session.add(ticket)

        # Cross-tenant: Tenant A ticket referencing Tenant B department
        with pytest.raises(IntegrityError):
            with Session(postgres_engine) as session, session.begin():
                ticket = Ticket(
                    tenant_id=tenant_a,
                    requester_id=user_a,
                    department_id=dept_b,  # Tenant B department!
                    category="software_access",
                    summary="Cross-tenant dept test",
                    description="Should fail",
                    idempotency_key="cross-tenant-2",
                    request_hash="b" * 64,
                )
                session.add(ticket)
    finally:
        _cleanup_tenant(postgres_engine, tenant_a)
        _cleanup_tenant(postgres_engine, tenant_b)


def test_postgres_cross_tenant_query_isolation(postgres_engine: Engine) -> None:
    """Verify tenant queries cannot read cross-tenant records."""
    tenant_a = uuid4()
    tenant_b = uuid4()

    try:
        user_a, dept_a = _seed_tenant_fixtures(postgres_engine, tenant_a)
        user_b, _ = _seed_tenant_fixtures(postgres_engine, tenant_b)

        # Create request under Tenant A
        context_a = TenantContext(tenant_a, user_a, "development_config")
        with Session(postgres_engine) as session:
            intake_service = ServiceDeskIntakeService(session)
            receipt_a = intake_service.accept_request(
                context=context_a,
                idempotency_key="tenant-iso-key",
                submitted_text="Tenant A test request",
            )

        # Query using Tenant B context -> must raise WorkflowExecutionNotFound
        context_b = TenantContext(tenant_b, user_b, "development_config")
        with Session(postgres_engine) as session:
            query_service = ServiceDeskQueryService()
            with pytest.raises(WorkflowExecutionNotFound):
                query_service.get(
                    session=session,
                    context=context_b,
                    request_id=receipt_a.request.id,
                )

            # Workflow repository also returns None for cross-tenant ID
            wf_repo = WorkflowExecutionRepository(session, tenant_b)
            assert wf_repo.get(receipt_a.workflow.id) is None
    finally:
        _cleanup_tenant(postgres_engine, tenant_a)
        _cleanup_tenant(postgres_engine, tenant_b)


# =============================================================================
# Category C: Idempotency & Conflict Verification
# =============================================================================


def test_postgres_concurrent_service_desk_intake_same_key_same_hash(
    postgres_engine: Engine,
) -> None:
    """Concurrent requests with same key and same body: exactly 1 created, both succeed."""
    tenant_id = uuid4()
    try:
        user_id, _ = _seed_tenant_fixtures(postgres_engine, tenant_id)
        context = TenantContext(tenant_id, user_id, "development_config")
        barrier = Barrier(2)

        def worker() -> ServiceDeskIntakeReceipt:
            barrier.wait(timeout=10.0)
            with Session(postgres_engine) as session:
                return ServiceDeskIntakeService(session).accept_request(
                    context=context,
                    idempotency_key="concurrent-intake-same-key",
                    submitted_text="CRM login failed with error 500",
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker), pool.submit(worker)]
            first, second = [future.result() for future in futures]

        assert first.request.id == second.request.id
        assert first.workflow.id == second.workflow.id
        assert sorted([first.request.created, second.request.created]) == [False, True]
        assert sorted([first.workflow.created, second.workflow.created]) == [False, True]

        with Session(postgres_engine) as session:
            req_count = session.scalar(
                select(func.count())
                .select_from(ServiceDeskRequest)
                .where(ServiceDeskRequest.tenant_id == tenant_id)
            )
            wf_count = session.scalar(
                select(func.count())
                .select_from(WorkflowExecution)
                .where(WorkflowExecution.tenant_id == tenant_id)
            )
            assert req_count == 1
            assert wf_count == 1
    finally:
        _cleanup_tenant(postgres_engine, tenant_id)


def test_postgres_concurrent_service_desk_intake_same_key_different_hash(
    postgres_engine: Engine,
) -> None:
    """Concurrent requests with same key and different body: 1 winner, 1 IdempotencyConflict."""
    tenant_id = uuid4()
    try:
        user_id, _ = _seed_tenant_fixtures(postgres_engine, tenant_id)
        context = TenantContext(tenant_id, user_id, "development_config")
        barrier = Barrier(2)

        def worker(text: str) -> ServiceDeskIntakeReceipt | str:
            barrier.wait(timeout=10.0)
            try:
                with Session(postgres_engine) as session:
                    return ServiceDeskIntakeService(session).accept_request(
                        context=context,
                        idempotency_key="concurrent-intake-diff-body",
                        submitted_text=text,
                    )
            except IdempotencyConflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(worker, "CRM access problem A"),
                pool.submit(worker, "Build console error B"),
            ]
            results = [future.result() for future in futures]

        assert sum(result == "conflict" for result in results) == 1
        assert sum(result != "conflict" for result in results) == 1

        with Session(postgres_engine) as session:
            count = session.scalar(
                select(func.count())
                .select_from(ServiceDeskRequest)
                .where(ServiceDeskRequest.tenant_id == tenant_id)
            )
            assert count == 1
    finally:
        _cleanup_tenant(postgres_engine, tenant_id)


def test_postgres_concurrent_ticket_fallback_same_key(postgres_engine: Engine) -> None:
    """Concurrent ticket creation with same key: exactly 1 ticket created."""
    tenant_id = uuid4()
    try:
        user_id, dept_id = _seed_tenant_fixtures(postgres_engine, tenant_id)
        context = TenantContext(tenant_id, user_id, "development_config")

        # First seed the intake request
        with Session(postgres_engine) as session:
            intake_receipt = ServiceDeskIntakeService(session).accept_request(
                context=context,
                idempotency_key="ticket-seed-request",
                submitted_text="Need IT support ticket",
            )
        request_id = intake_receipt.request.id
        barrier = Barrier(2)

        def worker() -> TicketFallbackReceipt:
            barrier.wait(timeout=10.0)
            return TicketFallbackService(
                session_factory=lambda: Session(postgres_engine),
                department_id=dept_id,
            ).create_or_get(
                context=context,
                service_desk_request_id=request_id,
                category="software_access",
                summary="Access failure requiring ticket",
                diagnostic_summary="Service returned 403",
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker), pool.submit(worker)]
            first, second = [future.result() for future in futures]

        assert first.id == second.id
        assert sorted([first.created, second.created]) == [False, True]

        with Session(postgres_engine) as session:
            ticket_count = session.scalar(
                select(func.count()).select_from(Ticket).where(Ticket.tenant_id == tenant_id)
            )
            assert ticket_count == 1
    finally:
        _cleanup_tenant(postgres_engine, tenant_id)


# =============================================================================
# Category D: Workflow CAS (Optimistic Locking) Verification
# =============================================================================


def test_postgres_concurrent_workflow_cas_transition(postgres_engine: Engine) -> None:
    """Two threads attempt CAS transition on same workflow: exactly 1 succeeds."""
    tenant_id = uuid4()
    try:
        user_id, _ = _seed_tenant_fixtures(postgres_engine, tenant_id)
        context = TenantContext(tenant_id, user_id, "development_config")

        with Session(postgres_engine) as session:
            receipt = ServiceDeskIntakeService(session).accept_request(
                context=context,
                idempotency_key="workflow-cas-test",
                submitted_text="CAS concurrency test",
            )
        workflow_id = receipt.workflow.id
        barrier = Barrier(2)

        def worker() -> bool:
            barrier.wait(timeout=10.0)
            with Session(postgres_engine) as session, session.begin():
                repo = WorkflowExecutionRepository(session, tenant_id)
                result = repo.transition(
                    execution_id=workflow_id,
                    expected_version=1,
                    expected_state=WorkflowExecutionStatus.QUEUED,
                    target_state=WorkflowExecutionStatus.RUNNING,
                    error_code=None,
                )
                return result is not None

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker), pool.submit(worker)]
            results = [future.result() for future in futures]

        # Exactly one thread succeeds in CAS update
        assert sum(results) == 1
        assert sum(not r for r in results) == 1

        with Session(postgres_engine) as session:
            wf = WorkflowExecutionRepository(session, tenant_id).get(workflow_id)
            assert wf is not None
            assert wf.state is WorkflowExecutionStatus.RUNNING
            assert wf.version == 2
    finally:
        _cleanup_tenant(postgres_engine, tenant_id)


# =============================================================================
# Category E: Transaction Atomicity Verification
# =============================================================================


def test_postgres_completion_transaction_atomicity_success(postgres_engine: Engine) -> None:
    """Successful finalize commits outcome, result_text, completed_at, and ticket atomically."""
    tenant_id = uuid4()
    try:
        user_id, dept_id = _seed_tenant_fixtures(postgres_engine, tenant_id)
        context = TenantContext(tenant_id, user_id, "development_config")

        with Session(postgres_engine) as session:
            intake_receipt = ServiceDeskIntakeService(session).accept_request(
                context=context,
                idempotency_key="atomicity-success-key",
                submitted_text="CRM access error",
            )

        # Transition to RUNNING
        with Session(postgres_engine) as session, session.begin():
            WorkflowExecutionRepository(session, tenant_id).transition(
                execution_id=intake_receipt.workflow.id,
                expected_version=1,
                expected_state=WorkflowExecutionStatus.QUEUED,
                target_state=WorkflowExecutionStatus.RUNNING,
                error_code=None,
            )

        completion_service = ServiceDeskCompletionService(department_id=dept_id)
        with Session(postgres_engine) as session:
            result = completion_service.finalize(
                session=session,
                context=context,
                request_id=intake_receipt.request.id,
                expected_workflow_version=2,
                outcome=ServiceDeskOutcome.TICKET_CREATED,
                response="CRM 发生服务故障，已为您转交工单。",
                ticket_required=True,
                ticket_category="software_access",
                ticket_summary="CRM 故障自动建单",
                ticket_diagnostic_summary="Service returned 500",
            )

        assert result.outcome is ServiceDeskOutcome.TICKET_CREATED
        assert result.completed_at is not None
        assert result.persisted is True
        assert result.ticket_id is not None

        # Verify atomic persistence in DB
        with Session(postgres_engine) as session:
            req = ServiceDeskRequestRepository(session, tenant_id).get(intake_receipt.request.id)
            assert req is not None
            assert req.outcome == ServiceDeskOutcome.TICKET_CREATED.value
            assert req.completed_at is not None
            assert req.ticket_id == result.ticket_id
            assert "CRM 发生服务故障" in (req.result_text or "")

            ticket = session.get(Ticket, result.ticket_id)
            assert ticket is not None
            assert ticket.tenant_id == tenant_id

            wf = WorkflowExecutionRepository(session, tenant_id).get(intake_receipt.workflow.id)
            assert wf is not None
            assert wf.state is WorkflowExecutionStatus.WAITING_USER
            assert wf.version == 3
    finally:
        _cleanup_tenant(postgres_engine, tenant_id)


def test_postgres_completion_transaction_atomicity_rollback_on_failure(
    postgres_engine: Engine,
) -> None:
    """Failed finalize (e.g. stale version) rolls back completely without partial state changes."""
    tenant_id = uuid4()
    try:
        user_id, dept_id = _seed_tenant_fixtures(postgres_engine, tenant_id)
        context = TenantContext(tenant_id, user_id, "development_config")

        with Session(postgres_engine) as session:
            intake_receipt = ServiceDeskIntakeService(session).accept_request(
                context=context,
                idempotency_key="atomicity-rollback-key",
                submitted_text="CRM access error",
            )

        completion_service = ServiceDeskCompletionService(department_id=dept_id)
        with pytest.raises(ConcurrentExecutionUpdate):
            with Session(postgres_engine) as session:
                # Workflow is still QUEUED (version 1), but we pass expected_workflow_version=99
                completion_service.finalize(
                    session=session,
                    context=context,
                    request_id=intake_receipt.request.id,
                    expected_workflow_version=99,  # Stale/invalid version!
                    outcome=ServiceDeskOutcome.TICKET_CREATED,
                    response="Should not be saved",
                    ticket_required=True,
                    ticket_category="software_access",
                    ticket_summary="Should not exist",
                    ticket_diagnostic_summary="Rollback test",
                )

        # Verify DB remained unmodified (PROCESSING, no completed_at, strictly 0 tickets)
        with Session(postgres_engine) as session:
            req = ServiceDeskRequestRepository(session, tenant_id).get(intake_receipt.request.id)
            assert req is not None
            assert req.outcome == ServiceDeskOutcome.PROCESSING.value
            assert req.completed_at is None
            assert req.ticket_id is None

            ticket_count = session.scalar(
                select(func.count()).select_from(Ticket).where(Ticket.tenant_id == tenant_id)
            )
            assert ticket_count == 0
    finally:
        _cleanup_tenant(postgres_engine, tenant_id)
