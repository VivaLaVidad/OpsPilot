"""Comprehensive unit and API tests for Milestone 2D.4:
Recovery, Controlled Reconciliation, Execution Trace, and Resource Lifecycle.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from app.agent.tools.service_status import (
    ServiceAvailability,
    ServiceStatusCode,
    ServiceStatusResult,
)
from app.agent.workflow import ServiceDeskAgentWorkflow
from app.api.dependencies.service_desk import get_service_desk_agent
from app.api.dependencies.tenant import get_tenant_context
from app.core.config import Settings
from app.db.base import Base
from app.db.models.audit import AuditLog
from app.db.models.enums import (
    ServiceDeskOutcome,
    ToolExecutionStatus,
    UserStatus,
    WorkflowExecutionStatus,
)
from app.db.models.identity import Department, User
from app.db.models.service_desk import ServiceDeskRequest
from app.db.models.tickets import Ticket
from app.db.models.workflow import ToolExecution, WorkflowExecution
from app.main import create_app
from app.repositories.audit_log import AuditLogRepository
from app.repositories.service_desk_request import ServiceDeskRequestRepository
from app.repositories.workflow_execution import WorkflowExecutionRepository
from app.security.tenant import TenantContext
from app.services.exceptions import ReconciliationConflict, ReconciliationNotRequired
from app.services.service_desk_reconciliation import ServiceDeskReconciliationService
from app.services.workflow_recovery import WorkflowRecoveryService
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture
def test_db(tmp_path) -> Iterator[tuple[sessionmaker[Session], object]]:
    database_path = tmp_path / "test-recovery-recon.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{database_path}",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(engine, "begin")
    def begin_sqlite_transaction(connection) -> None:
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        yield factory, engine
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def _seed_tenant_data(
    factory: sessionmaker[Session],
    tenant_id: UUID,
    actor_id: UUID,
    department_id: UUID,
) -> None:
    with factory() as session, session.begin():
        dept = Department(
            id=department_id,
            tenant_id=tenant_id,
            name="IT Operations Support",
        )
        user = User(
            id=actor_id,
            tenant_id=tenant_id,
            email=f"{actor_id}@example.test",
            display_name="Test Operator",
            status=UserStatus.ACTIVE,
        )
        session.add(dept)
        session.add(user)


def _seed_processing_request(
    factory: sessionmaker[Session],
    tenant_id: UUID,
    requester_id: UUID,
    *,
    request_id: UUID | None = None,
    created_at: datetime | None = None,
    with_started_tool: bool = True,
    outcome: str = "PROCESSING",
    workflow_state: WorkflowExecutionStatus = WorkflowExecutionStatus.RUNNING,
) -> tuple[UUID, UUID, UUID | None]:
    req_id = request_id or uuid4()
    wf_id = uuid4()
    tool_id: UUID | None = uuid4() if with_started_tool else None
    ts = created_at or datetime.now(UTC)

    with factory() as session, session.begin():
        wf = WorkflowExecution(
            id=wf_id,
            tenant_id=tenant_id,
            requester_id=requester_id,
            graph_thread_id=f"thread-{wf_id}",
            state=workflow_state,
            attempt=1,
            version=1,
            idempotency_key=f"idemp-{wf_id}",
            request_hash="a" * 64,
            created_at=ts,
            updated_at=ts,
        )
        session.add(wf)
        session.flush()

        completed_at = ts if outcome not in {"PROCESSING", "NEEDS_RECONCILIATION"} else None
        req = ServiceDeskRequest(
            id=req_id,
            tenant_id=tenant_id,
            requester_id=requester_id,
            submitted_text="CRM 无法登录且控制台白屏",
            request_hash="b" * 64,
            workflow_execution_id=wf_id,
            outcome=outcome,
            result_text=(
                "请求正在处理中，请稍后查询。"
                if outcome == "PROCESSING"
                else "工具执行结果暂时无法确认，系统不会自动重跑；请由 IT 支持人员对账。"
            ),
            completed_at=completed_at,
            created_at=ts,
            updated_at=ts,
        )
        session.add(req)

        if with_started_tool and tool_id:
            tool = ToolExecution(
                id=tool_id,
                tenant_id=tenant_id,
                execution_id=wf_id,
                tool_name="query_service_status",
                idempotency_key=f"{wf_id}:service-status:v1",
                request_hash="c" * 64,
                status=ToolExecutionStatus.STARTED,
                started_at=ts,
            )
            session.add(tool)

    return req_id, wf_id, tool_id


def _build_test_client(
    factory: sessionmaker[Session],
    engine: object,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    department_id: UUID,
) -> TestClient:
    db_name = getattr(getattr(engine, "url", None), "database", "test.db")
    settings = Settings(
        app_env="test",
        app_name="OpsPilot Recovery Test",
        database_url=f"sqlite+pysqlite:///{db_name}",
        development_tenant_id=tenant_id,
        development_actor_id=actor_id,
        it_support_department_id=department_id,
    )
    application: FastAPI = create_app(
        settings=settings, engine_factory=lambda *_args, **_kwargs: engine
    )
    tenant_context = TenantContext(
        tenant_id=tenant_id,
        actor_id=actor_id,
        source="development_config",
    )
    application.dependency_overrides[get_tenant_context] = lambda: tenant_context
    client = TestClient(application)
    client.__enter__()
    return client


def test_recovery_detects_and_escalates_stale_executions(test_db):
    factory, _ = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    # 1. Stale candidate: created 400 seconds ago
    past_time = datetime.now(UTC) - timedelta(seconds=400)
    stale_req_id, stale_wf_id, _ = _seed_processing_request(
        factory, tenant_id, actor_id, created_at=past_time
    )

    # 2. Fresh candidate: created just now
    fresh_req_id, _, _ = _seed_processing_request(
        factory, tenant_id, actor_id, created_at=datetime.now(UTC)
    )

    recovery_service = WorkflowRecoveryService(session_factory=factory)
    tenant_context = TenantContext(
        tenant_id=tenant_id,
        actor_id=actor_id,
        source="development_config",
    )

    # Execute recovery with 300s cutoff
    escalated = recovery_service.escalate_stale_executions(
        context=tenant_context,
        stale_after_seconds=300,
    )

    assert stale_req_id in escalated
    assert fresh_req_id not in escalated

    # Assert database state of escalated record
    with factory() as session:
        req = ServiceDeskRequestRepository(session, tenant_id).get(stale_req_id)
        assert req is not None
        assert req.outcome == ServiceDeskOutcome.NEEDS_RECONCILIATION.value
        assert "系统不会自动重跑" in req.result_text

        wf = WorkflowExecutionRepository(session, tenant_id).get(stale_wf_id)
        assert wf is not None
        assert wf.version == 2
        assert wf.error_code == "EXECUTION_STALE_NEEDS_RECONCILIATION"
        assert wf.state == WorkflowExecutionStatus.RUNNING

        # AuditLog row was written
        audit_logs = session.scalars(
            select(AuditLog).where(
                AuditLog.tenant_id == tenant_id,
                AuditLog.resource_id == stale_req_id,
                AuditLog.action == "workflow.stale_escalated",
            )
        ).all()
        assert len(audit_logs) == 1
        assert audit_logs[0].after_summary.get("outcome") == "NEEDS_RECONCILIATION"


def test_recovery_skips_terminal_executions(test_db):
    factory, _ = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    past_time = datetime.now(UTC) - timedelta(seconds=500)
    # Seed already completed request
    req_id, _, _ = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        created_at=past_time,
        outcome="ANSWERED",
        workflow_state=WorkflowExecutionStatus.SUCCEEDED,
    )

    recovery_service = WorkflowRecoveryService(session_factory=factory)
    tenant_context = TenantContext(
        tenant_id=tenant_id,
        actor_id=actor_id,
        source="development_config",
    )

    escalated = recovery_service.escalate_stale_executions(
        context=tenant_context,
        stale_after_seconds=300,
    )
    assert req_id not in escalated


def test_reconciliation_confirm_tool_succeeded_available(test_db):
    factory, _ = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    req_id, wf_id, tool_id = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        outcome="NEEDS_RECONCILIATION",
        workflow_state=WorkflowExecutionStatus.RUNNING,
    )

    reconcile_service = ServiceDeskReconciliationService(department_id=dept_id)
    tenant_context = TenantContext(
        tenant_id=tenant_id,
        actor_id=actor_id,
        source="development_config",
    )

    tool_result = ServiceStatusResult(
        software_identifier="CRM",
        service_status=ServiceStatusCode.OPERATIONAL,
        availability=ServiceAvailability.AVAILABLE,
        incident_summary=None,
        checked_at=datetime.now(UTC),
    )

    with factory() as session:
        receipt = reconcile_service.reconcile(
            session=session,
            context=tenant_context,
            request_id=req_id,
            resolution="CONFIRM_TOOL_SUCCEEDED",
            tool_result=tool_result,
        )

    assert receipt.outcome == ServiceDeskOutcome.ANSWERED
    assert receipt.workflow_status == WorkflowExecutionStatus.SUCCEEDED
    assert receipt.ticket_id is None
    assert "当前运行正常" in receipt.response

    # Verify tool ledger and audit log
    with factory() as session:
        tool_row = session.get(ToolExecution, tool_id)
        assert tool_row is not None
        assert tool_row.status == ToolExecutionStatus.SUCCEEDED
        assert tool_row.finished_at is not None
        assert tool_row.result["availability"] == "AVAILABLE"

        audit_row = session.scalar(
            select(AuditLog).where(
                AuditLog.tenant_id == tenant_id,
                AuditLog.resource_id == req_id,
                AuditLog.action == "reconcile",
            )
        )
        assert audit_row is not None
        assert audit_row.after_summary["resolution"] == "CONFIRM_TOOL_SUCCEEDED"
        assert audit_row.after_summary["outcome"] == "ANSWERED"


def test_reconciliation_confirm_tool_succeeded_outage_creates_ticket(test_db):
    factory, _ = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    req_id, wf_id, tool_id = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        outcome="NEEDS_RECONCILIATION",
        workflow_state=WorkflowExecutionStatus.RUNNING,
    )

    reconcile_service = ServiceDeskReconciliationService(department_id=dept_id)
    tenant_context = TenantContext(
        tenant_id=tenant_id,
        actor_id=actor_id,
        source="development_config",
    )

    tool_result = ServiceStatusResult(
        software_identifier="BUILD_CONSOLE",
        service_status=ServiceStatusCode.OUTAGE,
        availability=ServiceAvailability.OUTAGE,
        incident_summary="构建集群网络隔离",
        checked_at=datetime.now(UTC),
    )

    with factory() as session:
        receipt = reconcile_service.reconcile(
            session=session,
            context=tenant_context,
            request_id=req_id,
            resolution="CONFIRM_TOOL_SUCCEEDED",
            tool_result=tool_result,
        )

    assert receipt.outcome == ServiceDeskOutcome.TICKET_CREATED
    assert receipt.workflow_status == WorkflowExecutionStatus.WAITING_USER
    assert receipt.ticket_id is not None
    assert "已创建 IT 支持工单" in receipt.response

    with factory() as session:
        tool_row = session.get(ToolExecution, tool_id)
        assert tool_row is not None
        assert tool_row.status == ToolExecutionStatus.SUCCEEDED

        ticket_row = session.get(Ticket, receipt.ticket_id)
        assert ticket_row is not None
        assert ticket_row.tenant_id == tenant_id
        assert ticket_row.department_id == dept_id


def test_reconciliation_confirm_tool_failed_and_escalate(test_db):
    factory, _ = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    req_id, wf_id, tool_id = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        outcome="NEEDS_RECONCILIATION",
        workflow_state=WorkflowExecutionStatus.RUNNING,
    )

    reconcile_service = ServiceDeskReconciliationService(department_id=dept_id)
    tenant_context = TenantContext(
        tenant_id=tenant_id,
        actor_id=actor_id,
        source="development_config",
    )

    with factory() as session:
        receipt = reconcile_service.reconcile(
            session=session,
            context=tenant_context,
            request_id=req_id,
            resolution="CONFIRM_TOOL_FAILED_AND_ESCALATE",
            error_code="MOCK_TOOL_TIMEOUT",
            comment="网络探测超时，外部服务状态未知",
        )

    assert receipt.outcome == ServiceDeskOutcome.TICKET_CREATED
    assert receipt.workflow_status == WorkflowExecutionStatus.WAITING_USER
    assert receipt.ticket_id is not None

    with factory() as session:
        tool_row = session.get(ToolExecution, tool_id)
        assert tool_row is not None
        assert tool_row.status == ToolExecutionStatus.FAILED
        assert tool_row.error_code == "MOCK_TOOL_TIMEOUT"


def test_reconciliation_idempotency_and_conflict_handling(test_db):
    factory, _ = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    req_id, wf_id, _ = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        outcome="NEEDS_RECONCILIATION",
        workflow_state=WorkflowExecutionStatus.RUNNING,
    )

    reconcile_service = ServiceDeskReconciliationService(department_id=dept_id)
    tenant_context = TenantContext(
        tenant_id=tenant_id,
        actor_id=actor_id,
        source="development_config",
    )

    tool_result = ServiceStatusResult(
        software_identifier="CRM",
        service_status=ServiceStatusCode.OPERATIONAL,
        availability=ServiceAvailability.AVAILABLE,
        incident_summary=None,
        checked_at=datetime.now(UTC),
    )

    # 1. First reconciliation
    with factory() as session:
        receipt1 = reconcile_service.reconcile(
            session=session,
            context=tenant_context,
            request_id=req_id,
            resolution="CONFIRM_TOOL_SUCCEEDED",
            tool_result=tool_result,
        )
    assert receipt1.outcome == ServiceDeskOutcome.ANSWERED

    # 2. Idempotent replay: same resolution returns identical stored receipt
    with factory() as session:
        receipt2 = reconcile_service.reconcile(
            session=session,
            context=tenant_context,
            request_id=req_id,
            resolution="CONFIRM_TOOL_SUCCEEDED",
            tool_result=tool_result,
        )
    assert receipt2.outcome == receipt1.outcome
    assert receipt2.response == receipt1.response

    # 3. Conflicting reconciliation resolution raises ReconciliationConflict
    with factory() as session:
        with pytest.raises(ReconciliationConflict):
            reconcile_service.reconcile(
                session=session,
                context=tenant_context,
                request_id=req_id,
                resolution="CONFIRM_TOOL_FAILED_AND_ESCALATE",
            )


def test_reconciliation_rejects_unneeded_reconciliation_on_processing(test_db):
    factory, _ = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    # Request is still in PROCESSING, not yet marked NEEDS_RECONCILIATION
    req_id, _, _ = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        outcome="PROCESSING",
        workflow_state=WorkflowExecutionStatus.RUNNING,
    )

    reconcile_service = ServiceDeskReconciliationService(department_id=dept_id)
    tenant_context = TenantContext(
        tenant_id=tenant_id,
        actor_id=actor_id,
        source="development_config",
    )

    with factory() as session:
        with pytest.raises(ReconciliationNotRequired):
            reconcile_service.reconcile(
                session=session,
                context=tenant_context,
                request_id=req_id,
                resolution="CONFIRM_TOOL_FAILED_AND_ESCALATE",
            )


def test_http_reconcile_and_trace_endpoints(test_db):
    factory, engine = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    req_id, wf_id, tool_id = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        outcome="NEEDS_RECONCILIATION",
        workflow_state=WorkflowExecutionStatus.RUNNING,
    )

    client = _build_test_client(
        factory, engine, tenant_id=tenant_id, actor_id=actor_id, department_id=dept_id
    )

    custom_req_id = "test-corr-id-12345"

    # 1. POST /reconcile with custom X-Request-ID
    reconcile_payload = {
        "resolution": "CONFIRM_TOOL_FAILED_AND_ESCALATE",
        "error_code": "EXTERNAL_TIMEOUT",
        "comment": "人工核实上游服务宕机，转工单跟进",
    }
    response = client.post(
        f"/api/v1/service-desk/requests/{req_id}/reconcile",
        json=reconcile_payload,
        headers={"X-Request-ID": custom_req_id},
    )
    assert response.status_code == 200
    assert response.headers.get("X-Request-ID") == custom_req_id
    data = response.json()
    assert data["outcome"] == "TICKET_CREATED"
    assert data["ticket_id"] is not None

    # 2. GET /trace
    trace_res = client.get(
        f"/api/v1/service-desk/requests/{req_id}/trace",
        headers={"X-Request-ID": custom_req_id},
    )
    assert trace_res.status_code == 200
    assert trace_res.headers.get("X-Request-ID") == custom_req_id
    trace_data = trace_res.json()

    assert trace_data["request"]["id"] == str(req_id)
    assert trace_data["request"]["outcome"] == "TICKET_CREATED"
    assert trace_data["workflow"]["id"] == str(wf_id)
    assert trace_data["workflow"]["state"] == "WAITING_USER"
    assert len(trace_data["tool_executions"]) == 1
    assert trace_data["tool_executions"][0]["status"] == "FAILED"
    assert trace_data["tool_executions"][0]["error_code"] == "EXTERNAL_TIMEOUT"
    assert trace_data["ticket"] is not None
    assert trace_data["ticket"]["id"] == data["ticket_id"]
    assert len(trace_data["audit_logs"]) >= 1
    assert trace_data["audit_logs"][0]["action"] == "reconcile"
    client.close()


def test_cross_tenant_isolation_on_reconcile_and_trace(test_db):
    factory, engine = test_db
    tenant_a = uuid4()
    actor_a = uuid4()
    dept_a = uuid4()
    _seed_tenant_data(factory, tenant_a, actor_a, dept_a)

    tenant_b = uuid4()
    actor_b = uuid4()
    dept_b = uuid4()
    _seed_tenant_data(factory, tenant_b, actor_b, dept_b)

    # Seed request in Tenant A
    req_a, _, _ = _seed_processing_request(
        factory,
        tenant_a,
        actor_a,
        outcome="NEEDS_RECONCILIATION",
        workflow_state=WorkflowExecutionStatus.RUNNING,
    )

    # Client configured as Tenant B
    client_b = _build_test_client(
        factory, engine, tenant_id=tenant_b, actor_id=actor_b, department_id=dept_b
    )

    # Tenant B tries to reconcile Tenant A's request -> 404
    reconcile_res = client_b.post(
        f"/api/v1/service-desk/requests/{req_a}/reconcile",
        json={"resolution": "CONFIRM_TOOL_FAILED_AND_ESCALATE"},
    )
    assert reconcile_res.status_code == 404

    # Tenant B tries to GET trace of Tenant A's request -> 404
    trace_res = client_b.get(f"/api/v1/service-desk/requests/{req_a}/trace")
    assert trace_res.status_code == 404
    client_b.close()


def test_get_service_desk_agent_dependency_lifecycle():
    import asyncio
    from unittest.mock import AsyncMock

    async def _run() -> None:
        class DummyRequest:
            def __init__(self, settings: Settings, factory: sessionmaker[Session]) -> None:
                self.app = type("App", (), {"state": type("State", (), {})()})()
                self.app.state.settings = settings
                self.app.state.session_factory = factory

        settings = Settings(
            app_env="test",
            app_name="OpsPilot Lifecycle Test",
            postgres_host="localhost",
            postgres_port=5432,
            postgres_db="opspilot_test",
            postgres_user="postgres",
            postgres_password=SecretStr("secret"),
            llm_provider="fake",
        )
        # Case A: Standalone request (no shared adapter in app.state) -> local build and closes
        req = DummyRequest(settings, lambda: None)  # type: ignore

        generator = get_service_desk_agent(req)  # type: ignore
        agent = await anext(generator)
        assert isinstance(agent, ServiceDeskAgentWorkflow)

        with pytest.raises(StopAsyncIteration):
            await anext(generator)

        # Case B: Shared adapter in app.state -> reuses shared adapter, does not close on request
        mock_shared_adapter = AsyncMock()
        mock_shared_adapter.understand = AsyncMock()
        req.app.state.llm_adapter = mock_shared_adapter

        generator2 = get_service_desk_agent(req)  # type: ignore
        agent2 = await anext(generator2)
        assert isinstance(agent2, ServiceDeskAgentWorkflow)

        with pytest.raises(StopAsyncIteration):
            await anext(generator2)

        # Shared adapter's aclose MUST NOT have been called on request exit
        mock_shared_adapter.aclose.assert_not_called()

    asyncio.run(_run())


def test_app_lifespan_llm_adapter_singleton_and_cleanup():
    import asyncio
    from unittest.mock import AsyncMock, patch

    async def _run() -> None:
        settings = Settings(
            app_env="test",
            app_name="Lifespan Singleton Test",
            postgres_host="localhost",
            postgres_port=5432,
            postgres_db="opspilot_test",
            postgres_user="postgres",
            postgres_password=SecretStr("secret"),
            llm_provider="fake",
        )
        mock_adapter = AsyncMock()

        with patch("app.main.build_llm_adapter", return_value=mock_adapter):
            test_app = create_app(settings)
            async with test_app.router.lifespan_context(test_app):
                assert getattr(test_app.state, "llm_adapter", None) is mock_adapter
                mock_adapter.aclose.assert_not_called()

            # Upon lifespan shutdown, aclose was called once
            mock_adapter.aclose.assert_awaited_once()

    asyncio.run(_run())


def test_reconcile_confirm_tool_failed_without_ticket(test_db):
    factory, engine = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    req_id, wf_id, tool_id = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        outcome="NEEDS_RECONCILIATION",
        workflow_state=WorkflowExecutionStatus.RUNNING,
    )

    client = _build_test_client(
        factory, engine, tenant_id=tenant_id, actor_id=actor_id, department_id=dept_id
    )

    # Reconcile with create_ticket=False -> should transition to FAILED without creating a ticket
    res = client.post(
        f"/api/v1/service-desk/requests/{req_id}/reconcile",
        json={
            "resolution": "CONFIRM_TOOL_FAILED_AND_ESCALATE",
            "error_code": "EXTERNAL_FATAL_ERROR",
            "comment": "External tool completely unavailable, aborted",
            "create_ticket": False,
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["outcome"] == "FAILED"
    assert body["workflow_status"] == "FAILED"
    assert body["ticket_id"] is None
    assert "EXTERNAL_FATAL_ERROR" in body["response"]

    # Verify DB state
    with factory() as session:
        tool = session.get(ToolExecution, tool_id)
        assert tool.status == ToolExecutionStatus.FAILED
        assert tool.error_code == "EXTERNAL_FATAL_ERROR"

        wf = session.get(WorkflowExecution, wf_id)
        assert wf.state == WorkflowExecutionStatus.FAILED

        req = session.get(ServiceDeskRequest, req_id)
        assert req.outcome == "FAILED"
        assert req.ticket_id is None
        assert req.completed_at is not None

    client.close()


def test_request_id_middleware_charset_and_length(test_db):
    factory, engine = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    client = _build_test_client(
        factory, engine, tenant_id=tenant_id, actor_id=actor_id, department_id=dept_id
    )

    # 1. Valid request ID with allowed charset (alphanumeric, dot, underscore, hyphen) <= 64 chars
    valid_id = "trace.req_01-test.v1"
    res1 = client.get("/api/v1/health", headers={"X-Request-ID": valid_id})
    assert res1.status_code == 200
    assert res1.headers.get("x-request-id") == valid_id

    # 2. Overlong request ID (> 64 chars) -> rejected and replaced by generated UUID
    overlong_id = "a" * 65
    res2 = client.get("/api/v1/health", headers={"X-Request-ID": overlong_id})
    assert res2.status_code == 200
    returned_id2 = res2.headers.get("x-request-id")
    assert returned_id2 != overlong_id
    assert UUID(returned_id2)  # must be valid UUID

    # 3. Invalid characters (e.g. semicolon, space, quotes) -> rejected and replaced by UUID
    invalid_id = "test;drop table users;"
    res3 = client.get("/api/v1/health", headers={"X-Request-ID": invalid_id})
    assert res3.status_code == 200
    returned_id3 = res3.headers.get("x-request-id")
    assert returned_id3 != invalid_id
    assert UUID(returned_id3)

    client.close()


def test_audit_log_repository_append_alias(test_db):
    factory, _ = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    with factory() as session, session.begin():
        audit_repo = AuditLogRepository(session, tenant_id)
        # Test append alias
        record = audit_repo.append(
            actor_id=actor_id,
            actor_snapshot="test_actor",
            action="test.action",
            resource_type="service_desk_request",
            resource_id=uuid4(),
            request_id="req-123",
            before_summary={"k": "v1"},
            after_summary={"k": "v2"},
        )
        assert record.id is not None
        assert record.action == "test.action"


def test_reconcile_confirm_tool_succeeded_missing_tool_result_returns_422(test_db):
    factory, engine = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    req_id, _, _ = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        outcome="NEEDS_RECONCILIATION",
        workflow_state=WorkflowExecutionStatus.RUNNING,
    )

    client = _build_test_client(
        factory, engine, tenant_id=tenant_id, actor_id=actor_id, department_id=dept_id
    )

    # Missing tool_result when resolution is CONFIRM_TOOL_SUCCEEDED must yield HTTP 422 directly
    res = client.post(
        f"/api/v1/service-desk/requests/{req_id}/reconcile",
        json={"resolution": "CONFIRM_TOOL_SUCCEEDED"},
    )
    assert res.status_code == 422
    assert "tool_result" in res.text
    client.close()


def test_reconcile_duplicate_conflict_handling(test_db):
    factory, engine = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    req_id, _, _ = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        outcome="NEEDS_RECONCILIATION",
        workflow_state=WorkflowExecutionStatus.RUNNING,
    )

    client = _build_test_client(
        factory, engine, tenant_id=tenant_id, actor_id=actor_id, department_id=dept_id
    )

    # 1. Initial reconciliation with SUCCEEDED AVAILABLE -> ANSWERED
    res1 = client.post(
        f"/api/v1/service-desk/requests/{req_id}/reconcile",
        json={
            "resolution": "CONFIRM_TOOL_SUCCEEDED",
            "tool_result": {
                "software_identifier": "CRM",
                "service_status": "OPERATIONAL",
                "availability": "AVAILABLE",
                "incident_summary": None,
                "checked_at": datetime.now(UTC).isoformat(),
            },
        },
    )
    assert res1.status_code == 200
    assert res1.json()["outcome"] == "ANSWERED"

    # 2. Conflicting duplicate: attempting to reconcile an already ANSWERED request as FAILED -> 409
    res2 = client.post(
        f"/api/v1/service-desk/requests/{req_id}/reconcile",
        json={
            "resolution": "CONFIRM_TOOL_FAILED_AND_ESCALATE",
            "error_code": "EXTERNAL_TIMEOUT",
        },
    )
    assert res2.status_code == 409
    assert "conflicts" in res2.text or "outcome" in res2.text

    # 3. Conflicting duplicate: attempting to reconcile with a DIFFERENT software identifier -> 409
    res3 = client.post(
        f"/api/v1/service-desk/requests/{req_id}/reconcile",
        json={
            "resolution": "CONFIRM_TOOL_SUCCEEDED",
            "tool_result": {
                "software_identifier": "BUILD_CONSOLE",
                "service_status": "OPERATIONAL",
                "availability": "AVAILABLE",
                "incident_summary": None,
                "checked_at": datetime.now(UTC).isoformat(),
            },
        },
    )
    assert res3.status_code == 409
    client.close()


def test_recovery_does_not_escalate_queued_workflows(test_db):
    factory, _ = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    past = datetime.now(UTC) - timedelta(seconds=400)
    # Seed request in QUEUED state created in the past
    req_id, wf_id, _ = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        created_at=past,
        workflow_state=WorkflowExecutionStatus.QUEUED,
        with_started_tool=False,
    )

    recovery = WorkflowRecoveryService(factory)
    ctx = TenantContext(tenant_id=tenant_id, actor_id=actor_id, source="development_config")
    escalated = recovery.escalate_stale_executions(context=ctx, stale_after_seconds=300)

    # Must NOT escalate QUEUED workflow
    assert req_id not in escalated
    with factory() as session:
        wf = WorkflowExecutionRepository(session, tenant_id).get(wf_id)
        assert wf is not None
        assert wf.state == WorkflowExecutionStatus.QUEUED
        assert wf.version == 1


def test_audit_log_stores_real_x_request_id_and_trace_reflects_it(test_db):
    factory, engine = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    req_id, _, _ = _seed_processing_request(
        factory,
        tenant_id,
        actor_id,
        outcome="NEEDS_RECONCILIATION",
        workflow_state=WorkflowExecutionStatus.RUNNING,
    )

    client = _build_test_client(
        factory, engine, tenant_id=tenant_id, actor_id=actor_id, department_id=dept_id
    )

    custom_corr_id = "trace-corr-id-007"
    recon_res = client.post(
        f"/api/v1/service-desk/requests/{req_id}/reconcile",
        headers={"X-Request-ID": custom_corr_id},
        json={
            "resolution": "CONFIRM_TOOL_FAILED_AND_ESCALATE",
            "error_code": "CUSTOM_RECON_ERR",
            "create_ticket": False,
        },
    )
    assert recon_res.status_code == 200

    # Query trace and assert audit log item has the actual X-Request-ID
    trace_res = client.get(f"/api/v1/service-desk/requests/{req_id}/trace")
    assert trace_res.status_code == 200
    trace_body = trace_res.json()
    recon_audit = next(a for a in trace_body["audit_logs"] if a["action"] == "reconcile")
    assert recon_audit["request_id"] == custom_corr_id
    client.close()


def test_list_recent_requests_and_cross_tenant_isolation(test_db):
    factory, engine = test_db
    tenant_a = uuid4()
    actor_a = uuid4()
    dept_a = uuid4()
    _seed_tenant_data(factory, tenant_a, actor_a, dept_a)

    tenant_b = uuid4()
    actor_b = uuid4()
    dept_b = uuid4()
    _seed_tenant_data(factory, tenant_b, actor_b, dept_b)

    req_a, _, _ = _seed_processing_request(factory, tenant_a, actor_a)
    req_b, _, _ = _seed_processing_request(factory, tenant_b, actor_b)

    client_a = _build_test_client(
        factory, engine, tenant_id=tenant_a, actor_id=actor_a, department_id=dept_a
    )

    res = client_a.get("/api/v1/service-desk/requests?limit=10")
    assert res.status_code == 200
    items = res.json()
    ids = [item["id"] for item in items]
    assert str(req_a) in ids
    assert str(req_b) not in ids  # strict isolation
    client_a.close()


def test_runtime_info_endpoint_sanitizes_secrets(test_db):
    factory, engine = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    client = _build_test_client(
        factory, engine, tenant_id=tenant_id, actor_id=actor_id, department_id=dept_id
    )

    res = client.get("/api/v1/service-desk/runtime-info")
    assert res.status_code == 200
    data = res.json()
    assert "app_env" in data
    assert "llm_provider" in data
    assert "database_dialect" in data
    assert "allowlisted_tools" in data
    assert "CRM" in data["allowlisted_tools"]
    # Secrets must NEVER be present
    text = res.text
    assert "api_key" not in text
    assert "secret" not in text.lower()
    assert "password" not in text.lower()
    client.close()


def test_demo_console_static_endpoint(test_db):
    factory, engine = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    client = _build_test_client(
        factory, engine, tenant_id=tenant_id, actor_id=actor_id, department_id=dept_id
    )

    res = client.get("/demo")
    assert res.status_code == 200
    assert "text/html" in res.headers.get("content-type", "")
    assert "OpsPilot" in res.text
    client.close()


def test_demo_simulate_stalled_and_production_protection(test_db):
    factory, engine = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()
    _seed_tenant_data(factory, tenant_id, actor_id, dept_id)

    # Case A: in test/development, simulate-stalled succeeds
    client = _build_test_client(
        factory, engine, tenant_id=tenant_id, actor_id=actor_id, department_id=dept_id
    )
    res = client.post("/api/v1/service-desk/demo/simulate-stalled")
    assert res.status_code == 202
    body = res.json()
    assert body["outcome"] == "NEEDS_RECONCILIATION"
    client.close()

    # Case B: in production, simulate-stalled is strictly 403 Forbidden
    prod_settings = Settings(
        app_env="production",
        app_name="Prod Protection Test",
        postgres_host="localhost",
        postgres_port=5432,
        postgres_db="opspilot",
        postgres_user="prod_user",
        postgres_password=SecretStr("prod_pass_123"),
        database_url="postgresql+psycopg://prod_user:prod_pass_123@localhost:5432/opspilot",
        llm_provider="openai_compatible",
        llm_api_key=SecretStr("sk-prod-test-key-00000000"),
        llm_model="gpt-4o",
    )
    prod_app = create_app(prod_settings, engine_factory=lambda *a, **kw: engine)
    prod_client = TestClient(prod_app)
    prod_res = prod_client.post("/api/v1/service-desk/demo/simulate-stalled")
    assert prod_res.status_code == 403
    assert "forbidden" in prod_res.text.lower()
    prod_client.close()
