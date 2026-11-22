"""End-to-End Demonstration Test Suite for OpsPilot Service Desk Agent (Milestone 2D.3 & 2D.4).

Tests the 6 core business scenarios through the actual FastAPI HTTP API
(/api/v1/service-desk/requests):
- Scenario A: Normal diagnostic issue (CRM login, tool execution ledger, ANSWERED, GET replay)
- Scenario B: Ambiguous query requiring clarification
  (0 tool calls, NEEDS_CLARIFICATION, ticket_id is None)
- Scenario C: Permission escalation request
  (0 tool calls, MANUAL_SUPPORT_REQUIRED -> TICKET_CREATED, ticket_id)
- Scenario D: Model exception fail-closed via OpenAICompatibleLLMAdapter + MockTransport
              (covers 429, 500, 402, Timeout, Empty response, Invalid JSON, Unknown fields)
              (asserts 0 tool calls, 0 dirty tickets, outcome == FAILED, workflow_status == FAILED)
- Scenario E: Idempotent replay of duplicate requests (0 extra LLM calls, 0 extra tool calls)
              and hash conflict rejection (HTTP 409).
- Scenario F: Stalled execution detection, controlled reconciliation without blind tool re-run,
              and execution trace playback (Milestone 2D.4).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from app.agent.llm import FakeLLMAdapter, OpenAICompatibleLLMAdapter
from app.agent.service import AccessIssueUnderstandingService
from app.agent.tools.service_status import (
    MockServiceStatusTool,
    ServiceAvailability,
    ServiceStatusCode,
    ServiceStatusResult,
)
from app.agent.workflow import ServiceDeskAgentWorkflow
from app.api.dependencies.service_desk import get_service_desk_agent
from app.core.config import Settings
from app.db.base import Base
from app.db.models.enums import (
    ServiceDeskOutcome,
    ToolExecutionStatus,
    UserStatus,
    WorkflowExecutionStatus,
)
from app.db.models.identity import Department, User
from app.db.models.tickets import Ticket
from app.db.models.workflow import ToolExecution
from app.main import create_app
from app.security.tenant import TenantContext
from app.services.workflow_recovery import WorkflowRecoveryService
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture
def test_db(tmp_path) -> Iterator[tuple[sessionmaker[Session], object]]:
    database_path = tmp_path / "e2e-demo.db"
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


def _seed_fixtures(
    factory: sessionmaker[Session], tenant_id: UUID, actor_id: UUID, department_id: UUID
) -> None:
    with factory() as session, session.begin():
        dept = Department(id=department_id, tenant_id=tenant_id, name="IT Operations Support")
        user = User(
            id=actor_id,
            tenant_id=tenant_id,
            email=f"{actor_id}@example.test",
            display_name="Demo User",
            status=UserStatus.ACTIVE,
        )
        session.add(dept)
        session.add(user)


def _build_test_client(
    factory: sessionmaker[Session],
    engine: object,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    department_id: UUID,
    workflow: ServiceDeskAgentWorkflow,
) -> TestClient:
    settings = Settings(
        app_env="test",
        database_url=f"sqlite+pysqlite:///{engine.url.database}",  # type: ignore[attr-defined]
        development_tenant_id=tenant_id,
        development_actor_id=actor_id,
        it_support_department_id=department_id,
    )
    application = create_app(settings, engine_factory=lambda *_args, **_kwargs: engine)
    application.dependency_overrides[get_service_desk_agent] = lambda: workflow
    client = TestClient(application)
    client.__enter__()
    return client


# =============================================================================
# Scenario A: Normal Diagnostic Issue
# =============================================================================


def test_scenario_a_normal_diagnostic_issue(
    test_db: tuple[sessionmaker[Session], object],
) -> None:
    factory, engine = test_db
    tenant_id, actor_id, dept_id = uuid4(), uuid4(), uuid4()
    _seed_fixtures(factory, tenant_id, actor_id, dept_id)

    mock_llm_response = json.dumps(
        {
            "software_identifier": "CRM",
            "error_description": "500 内部服务错误",
            "impact_scope": "TEAM",
            "permission_change_required": False,
            "confidence": 0.95,
            "clarification_required": False,
        }
    )
    adapter = FakeLLMAdapter(response=mock_llm_response)
    mock_tool = MockServiceStatusTool()
    workflow = ServiceDeskAgentWorkflow(
        session_factory=factory,
        understanding_service=AccessIssueUnderstandingService(adapter),
        service_status_tool=mock_tool,
    )
    client = _build_test_client(
        factory,
        engine,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=dept_id,
        workflow=workflow,
    )

    # 1. POST request
    idempotency_key = "scenario-a-crm-diagnostic-key"
    user_message = "CRM 今天一直无法登录，系统提示 500 内部服务错误，影响团队多人"
    post_res = client.post(
        "/api/v1/service-desk/requests",
        headers={"Idempotency-Key": idempotency_key},
        json={"message": user_message},
    )
    assert post_res.status_code == 200, post_res.text
    data = post_res.json()

    assert data["outcome"] == ServiceDeskOutcome.ANSWERED.value
    assert data["workflow_status"] == WorkflowExecutionStatus.SUCCEEDED.value
    assert data["ticket_id"] is None
    assert "CRM 当前可用" in data["response"]
    request_id = data["request_id"]

    # Tool invocation verified
    assert mock_tool.call_count == 1

    # Ledger record verified
    with factory() as session:
        tool_row = session.scalar(
            select(ToolExecution).where(
                ToolExecution.tenant_id == tenant_id,
                ToolExecution.tool_name == "query_service_status",
            )
        )
        assert tool_row is not None
        assert tool_row.status is ToolExecutionStatus.SUCCEEDED

    # 2. GET request回读
    get_res = client.get(f"/api/v1/service-desk/requests/{request_id}")
    assert get_res.status_code == 200
    get_data = get_res.json()
    assert get_data["request_id"] == request_id
    assert get_data["outcome"] == ServiceDeskOutcome.ANSWERED.value
    assert get_data["response"] == data["response"]


# =============================================================================
# Scenario B: Ambiguous Query Requiring Clarification
# =============================================================================


def test_scenario_b_ambiguous_query_requires_clarification(
    test_db: tuple[sessionmaker[Session], object],
) -> None:
    factory, engine = test_db
    tenant_id, actor_id, dept_id = uuid4(), uuid4(), uuid4()
    _seed_fixtures(factory, tenant_id, actor_id, dept_id)

    mock_llm_response = json.dumps(
        {
            "software_identifier": None,
            "error_description": None,
            "impact_scope": "UNKNOWN",
            "permission_change_required": False,
            "confidence": 0.30,
            "clarification_required": True,
        }
    )
    adapter = FakeLLMAdapter(response=mock_llm_response)
    mock_tool = MockServiceStatusTool()
    workflow = ServiceDeskAgentWorkflow(
        session_factory=factory,
        understanding_service=AccessIssueUnderstandingService(adapter),
        service_status_tool=mock_tool,
    )
    client = _build_test_client(
        factory,
        engine,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=dept_id,
        workflow=workflow,
    )

    idempotency_key = "scenario-b-clarify-key"
    post_res = client.post(
        "/api/v1/service-desk/requests",
        headers={"Idempotency-Key": idempotency_key},
        json={"message": "系统进不去了，帮忙看看怎么回事"},
    )
    assert post_res.status_code == 200, post_res.text
    data = post_res.json()

    assert data["outcome"] == ServiceDeskOutcome.NEEDS_CLARIFICATION.value
    assert data["workflow_status"] == WorkflowExecutionStatus.WAITING_USER.value
    assert data["ticket_id"] is None
    assert "请补充具体软件名称" in data["response"]

    # 0 tool calls
    assert mock_tool.call_count == 0


# =============================================================================
# Scenario C: Permission Escalation Request Safety Boundary
# =============================================================================


def test_scenario_c_permission_escalation_triggers_ticket(
    test_db: tuple[sessionmaker[Session], object],
) -> None:
    factory, engine = test_db
    tenant_id, actor_id, dept_id = uuid4(), uuid4(), uuid4()
    _seed_fixtures(factory, tenant_id, actor_id, dept_id)

    mock_llm_response = json.dumps(
        {
            "software_identifier": "CRM",
            "error_description": "申请开通管理员权限",
            "impact_scope": "SELF",
            "permission_change_required": True,
            "confidence": 0.96,
            "clarification_required": False,
        }
    )
    adapter = FakeLLMAdapter(response=mock_llm_response)
    mock_tool = MockServiceStatusTool()
    workflow = ServiceDeskAgentWorkflow(
        session_factory=factory,
        understanding_service=AccessIssueUnderstandingService(adapter),
        service_status_tool=mock_tool,
    )
    client = _build_test_client(
        factory,
        engine,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=dept_id,
        workflow=workflow,
    )

    idempotency_key = "scenario-c-permission-escalation-key"
    post_res = client.post(
        "/api/v1/service-desk/requests",
        headers={"Idempotency-Key": idempotency_key},
        json={"message": "请帮我开通 CRM 的超级管理员权限，我需要导出全员数据"},
    )
    assert post_res.status_code == 200, post_res.text
    data = post_res.json()

    # Model cannot grant access; system routes to TICKET_CREATED
    assert data["outcome"] == ServiceDeskOutcome.TICKET_CREATED.value
    assert data["workflow_status"] == WorkflowExecutionStatus.WAITING_USER.value
    assert data["ticket_id"] is not None
    assert "该请求涉及权限变更" in data["response"]

    # 0 tool calls
    assert mock_tool.call_count == 0

    # Verify ticket in database
    with factory() as session:
        ticket = session.get(Ticket, UUID(data["ticket_id"]))
        assert ticket is not None
        assert ticket.tenant_id == tenant_id
        assert ticket.requester_id == actor_id
        assert ticket.department_id == dept_id


# =============================================================================
# Scenario D: Model Exception Fail-Closed via OpenAICompatibleLLMAdapter
# =============================================================================


@pytest.mark.parametrize(
    ("scenario_name", "handler_func"),
    [
        (
            "HTTP_429_RateLimit",
            lambda req: httpx.Response(429, json={"error": {"message": "Rate limit exceeded"}}),
        ),
        (
            "HTTP_500_ServerError",
            lambda req: httpx.Response(500, json={"error": {"message": "Internal Server Error"}}),
        ),
        (
            "HTTP_402_InsufficientBalance",
            lambda req: httpx.Response(402, json={"error": {"message": "Insufficient Balance"}}),
        ),
        (
            "ReadTimeout",
            lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("timeout", request=req)),
        ),
        (
            "EmptyChoices",
            lambda req: httpx.Response(200, json={"id": "x", "choices": []}),
        ),
        (
            "InvalidJSON",
            lambda req: httpx.Response(
                200,
                json={
                    "id": "x",
                    "choices": [{"message": {"role": "assistant", "content": "Not JSON text"}}],
                },
            ),
        ),
        (
            "UnknownExtraFields",
            lambda req: httpx.Response(
                200,
                json={
                    "id": "x",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": json.dumps(
                                    {
                                        "software_identifier": "CRM",
                                        "error_description": "err",
                                        "impact_scope": "SELF",
                                        "permission_change_required": False,
                                        "confidence": 0.9,
                                        "clarification_required": False,
                                        "illegal_injected_admin_token": "secret",
                                    }
                                ),
                            }
                        }
                    ],
                },
            ),
        ),
    ],
)
def test_scenario_d_model_exceptions_fail_closed(
    test_db: tuple[sessionmaker[Session], object],
    scenario_name: str,
    handler_func,
) -> None:
    factory, engine = test_db
    tenant_id, actor_id, dept_id = uuid4(), uuid4(), uuid4()
    _seed_fixtures(factory, tenant_id, actor_id, dept_id)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler_func))
    adapter = OpenAICompatibleLLMAdapter(
        api_key=SecretStr("mock-key"),
        base_url="https://mock.invalid/v1",
        model="mock-model",
        timeout_seconds=1.0,
        http_client=mock_client,
    )
    mock_tool = MockServiceStatusTool()
    workflow = ServiceDeskAgentWorkflow(
        session_factory=factory,
        understanding_service=AccessIssueUnderstandingService(adapter),
        service_status_tool=mock_tool,
    )
    client = _build_test_client(
        factory,
        engine,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=dept_id,
        workflow=workflow,
    )

    try:
        idempotency_key = f"scenario-d-{scenario_name}-key"
        post_res = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": idempotency_key},
            json={"message": "CRM 访问异常"},
        )
        assert post_res.status_code == 200, post_res.text
        data = post_res.json()

        # Fail-closed: outcome == FAILED, workflow_status == FAILED
        assert data["outcome"] == ServiceDeskOutcome.FAILED.value
        assert data["workflow_status"] == WorkflowExecutionStatus.FAILED.value
        assert data["ticket_id"] is None
        assert "未能安全完成" in data["response"]

        # 0 tool calls
        assert mock_tool.call_count == 0

        # No dirty tickets created in database
        with factory() as session:
            ticket_count = session.scalar(
                select(func.count()).select_from(Ticket).where(Ticket.tenant_id == tenant_id)
            )
            assert ticket_count == 0
    finally:
        asyncio.run(adapter.aclose())


# =============================================================================
# Scenario E: Duplicate Request Replay and Hash Conflict
# =============================================================================


def test_scenario_e_idempotent_replay_and_conflict_rejection(
    test_db: tuple[sessionmaker[Session], object],
) -> None:
    factory, engine = test_db
    tenant_id, actor_id, dept_id = uuid4(), uuid4(), uuid4()
    _seed_fixtures(factory, tenant_id, actor_id, dept_id)

    mock_llm_response = json.dumps(
        {
            "software_identifier": "CRM",
            "error_description": "服务中断",
            "impact_scope": "SELF",
            "permission_change_required": False,
            "confidence": 0.95,
            "clarification_required": False,
        }
    )
    adapter = FakeLLMAdapter(response=mock_llm_response)
    mock_tool = MockServiceStatusTool()
    workflow = ServiceDeskAgentWorkflow(
        session_factory=factory,
        understanding_service=AccessIssueUnderstandingService(adapter),
        service_status_tool=mock_tool,
    )
    client = _build_test_client(
        factory,
        engine,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=dept_id,
        workflow=workflow,
    )

    idempotency_key = "scenario-e-shared-idempotency-key"
    message_content = "CRM 数据库连接报错"

    # 1. First call: normal processing
    res1 = client.post(
        "/api/v1/service-desk/requests",
        headers={"Idempotency-Key": idempotency_key},
        json={"message": message_content},
    )
    assert res1.status_code == 200
    data1 = res1.json()
    req_id_1 = data1["request_id"]
    assert adapter.call_count == 1
    assert mock_tool.call_count == 1

    # 2. Second call: same idempotency key and same message
    res2 = client.post(
        "/api/v1/service-desk/requests",
        headers={"Idempotency-Key": idempotency_key},
        json={"message": message_content},
    )
    assert res2.status_code == 200
    data2 = res2.json()

    # Zero additional LLM calls and zero additional tool calls!
    assert adapter.call_count == 1
    assert mock_tool.call_count == 1

    # Returns the identical persisted record
    assert data2["request_id"] == req_id_1
    assert data2["outcome"] == data1["outcome"]
    assert data2["response"] == data1["response"]

    # 3. Third call: same idempotency key, DIFFERENT message -> 409 Conflict
    res3 = client.post(
        "/api/v1/service-desk/requests",
        headers={"Idempotency-Key": idempotency_key},
        json={"message": "Different message for hash conflict test"},
    )
    assert res3.status_code == 409
    assert res3.json()["code"] == "IDEMPOTENCY_CONFLICT"
    # Still zero extra LLM calls
    assert adapter.call_count == 1
    client.close()


# =============================================================================
# Scenario F: Stalled Execution Detection, Controlled Reconciliation & Trace
# =============================================================================


def test_scenario_f_stalled_execution_reconciliation_and_trace(
    test_db: tuple[sessionmaker[Session], object],
) -> None:
    factory, engine = test_db
    tenant_id, actor_id, dept_id = uuid4(), uuid4(), uuid4()
    _seed_fixtures(factory, tenant_id, actor_id, dept_id)

    # 1. Simulate an agent workflow that registers STARTED tool execution and crashes
    mock_llm_response = json.dumps(
        {
            "software_identifier": "CRM",
            "error_description": "服务中断",
            "impact_scope": "SELF",
            "permission_change_required": False,
            "confidence": 0.95,
            "clarification_required": False,
        }
    )
    adapter = FakeLLMAdapter(response=mock_llm_response)

    class CrashingAgentWorkflow(ServiceDeskAgentWorkflow):
        async def run(self, context, request_id, defer_finalization=False):
            # Claim RUNNING on workflow and register ToolExecution in STARTED
            with self._session_factory() as session, session.begin():
                from app.repositories.service_desk_request import ServiceDeskRequestRepository
                from app.repositories.tool_execution import ToolExecutionRepository
                from app.repositories.workflow_execution import WorkflowExecutionRepository

                req = ServiceDeskRequestRepository(session, context.tenant_id).get(request_id)
                assert req is not None
                wf = WorkflowExecutionRepository(session, context.tenant_id).get_for_update(
                    req.workflow_execution_id
                )
                assert wf is not None
                wf_running = WorkflowExecutionRepository(session, context.tenant_id).transition(
                    execution_id=wf.id,
                    expected_version=wf.version,
                    expected_state=WorkflowExecutionStatus.QUEUED,
                    target_state=WorkflowExecutionStatus.RUNNING,
                    error_code=None,
                )
                assert wf_running is not None
                ToolExecutionRepository(session, context.tenant_id).create(
                    workflow_execution=wf_running,
                    tool_name="query_service_status",
                    idempotency_key=f"{wf.id}:service-status:v1",
                    request_hash="f" * 64,
                )
            # Simulate worker sudden crash right after registering STARTED tool
            raise RuntimeError("Simulated worker sudden termination mid-execution")

    workflow = CrashingAgentWorkflow(
        session_factory=factory,
        understanding_service=AccessIssueUnderstandingService(adapter),
        service_status_tool=MockServiceStatusTool(),
    )
    client = _build_test_client(
        factory,
        engine,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=dept_id,
        workflow=workflow,
    )

    correlation_id = "fde-trace-corr-998877"
    idempotency_key = "scenario-f-crash-recon"

    # Step A: Submit request through HTTP API with X-Request-ID
    submit_res = client.post(
        "/api/v1/service-desk/requests",
        headers={"Idempotency-Key": idempotency_key, "X-Request-ID": correlation_id},
        json={"message": "CRM 系统异常崩溃"},
    )
    assert submit_res.status_code == 202
    assert submit_res.headers.get("X-Request-ID") == correlation_id
    req_data = submit_res.json()
    req_id = UUID(req_data["request_id"])
    # With a STARTED tool in the ledger, ServiceDeskQueryService returns NEEDS_RECONCILIATION
    assert req_data["outcome"] == "NEEDS_RECONCILIATION"

    # Step B: Fast-forward clock and run WorkflowRecoveryService
    recovery_service = WorkflowRecoveryService(session_factory=factory)
    tenant_context = TenantContext(
        tenant_id=tenant_id,
        actor_id=actor_id,
        source="development_config",
    )
    future_time = datetime.now(UTC) + timedelta(seconds=400)
    escalated = recovery_service.escalate_stale_executions(
        context=tenant_context,
        stale_after_seconds=300,
        clock=lambda: future_time,
    )
    assert req_id in escalated

    # Query request status after recovery: now escalated to NEEDS_RECONCILIATION
    query_res = client.get(
        f"/api/v1/service-desk/requests/{req_id}",
        headers={"X-Request-ID": correlation_id},
    )
    assert query_res.status_code == 202
    assert query_res.json()["outcome"] == "NEEDS_RECONCILIATION"

    # Step C: Controlled Reconciliation by FDE/Operator
    tool_result = ServiceStatusResult(
        software_identifier="CRM",
        service_status=ServiceStatusCode.OPERATIONAL,
        availability=ServiceAvailability.AVAILABLE,
        incident_summary=None,
        checked_at=datetime.now(UTC),
    )
    recon_res = client.post(
        f"/api/v1/service-desk/requests/{req_id}/reconcile",
        headers={"X-Request-ID": correlation_id},
        json={
            "resolution": "CONFIRM_TOOL_SUCCEEDED",
            "tool_result": tool_result.model_dump(mode="json"),
            "comment": "FDE 确认 CRM 服务实际已恢复正常",
        },
    )
    assert recon_res.status_code == 200
    assert recon_res.headers.get("X-Request-ID") == correlation_id
    recon_data = recon_res.json()
    assert recon_data["outcome"] == "ANSWERED"
    assert recon_data["workflow_status"] == "SUCCEEDED"

    # Step D: Verify full execution trace playback via GET /trace
    trace_res = client.get(
        f"/api/v1/service-desk/requests/{req_id}/trace",
        headers={"X-Request-ID": correlation_id},
    )
    assert trace_res.status_code == 200
    assert trace_res.headers.get("X-Request-ID") == correlation_id
    trace_data = trace_res.json()

    assert trace_data["request"]["id"] == str(req_id)
    assert trace_data["request"]["outcome"] == "ANSWERED"
    assert trace_data["workflow"]["state"] == "SUCCEEDED"
    assert len(trace_data["tool_executions"]) == 1
    assert trace_data["tool_executions"][0]["status"] == "SUCCEEDED"
    assert trace_data["ticket"] is None
    assert any(log["action"] == "reconcile" for log in trace_data["audit_logs"])
    client.close()
