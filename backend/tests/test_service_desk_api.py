from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from app.agent.llm import FakeLLMAdapter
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
from app.db.models.service_desk import ServiceDeskRequest
from app.db.models.tickets import Ticket
from app.db.models.workflow import ToolExecution, WorkflowExecution
from app.main import create_app
from app.security.tenant import TenantContext
from app.services.service_desk_intake import ServiceDeskIntakeService
from app.services.tool_execution import ToolExecutionService
from app.services.workflow_execution import WorkflowExecutionService
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture
def database(tmp_path) -> Iterator[tuple[sessionmaker[Session], object]]:
    database_path = tmp_path / "service-desk-api.db"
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


def _understanding(
    *, software: str | None = "CRM", permission: bool = False, clarify: bool = False
) -> str:
    return json.dumps(
        {
            "software_identifier": software,
            "error_description": "权限不足",
            "impact_scope": "SELF",
            "permission_change_required": permission,
            "confidence": 0.95 if not clarify else 0.4,
            "clarification_required": clarify,
        },
        ensure_ascii=False,
    )


def _build_client(
    database: tuple[sessionmaker[Session], object],
    *,
    tenant_id: UUID,
    actor_id: UUID,
    department_id: UUID | None,
    adapter: FakeLLMAdapter,
    tool: MockServiceStatusTool,
) -> tuple[TestClient, ServiceDeskAgentWorkflow]:
    session_factory, engine = database
    settings = Settings(
        app_env="test",
        database_url=f"sqlite+pysqlite:///{engine.url.database}",
        development_tenant_id=tenant_id,
        development_actor_id=actor_id,
        it_support_department_id=department_id,
    )
    application = create_app(settings, engine_factory=lambda *_args, **_kwargs: engine)
    workflow = ServiceDeskAgentWorkflow(
        session_factory=session_factory,
        understanding_service=AccessIssueUnderstandingService(adapter),
        service_status_tool=tool,
    )
    application.dependency_overrides[get_service_desk_agent] = lambda: workflow
    return TestClient(application), workflow


def _seed(
    factory: sessionmaker[Session], tenant_id: UUID, actor_id: UUID, department_id: UUID
) -> None:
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


def test_crm_post_persists_answer_and_get_returns_same_result(
    database: tuple[sessionmaker[Session], object],
) -> None:
    factory, _ = database
    tenant_id, actor_id, department_id = uuid4(), uuid4(), uuid4()
    _seed(factory, tenant_id, actor_id, department_id)
    adapter = FakeLLMAdapter(_understanding())
    tool = MockServiceStatusTool()
    client, _workflow = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=department_id,
        adapter=adapter,
        tool=tool,
    )
    with client:
        created = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "crm-1"},
            json={"message": "无法登录公司 CRM"},
        )
        assert created.status_code == 200, created.text
        payload = created.json()
        assert payload["outcome"] == ServiceDeskOutcome.ANSWERED.value
        assert payload["workflow_status"] == WorkflowExecutionStatus.SUCCEEDED.value
        assert payload["ticket_id"] is None
        fetched = client.get(f"/api/v1/service-desk/requests/{payload['request_id']}")
    assert fetched.status_code == 200
    assert fetched.json() == payload
    assert adapter.call_count == 1
    assert tool.call_count == 1
    with factory() as session:
        request = session.get(ServiceDeskRequest, UUID(payload["request_id"]))
        assert request is not None
        assert request.outcome == ServiceDeskOutcome.ANSWERED.value
        assert request.result_text == payload["response"]


def test_permission_request_creates_one_ticket_using_server_department(
    database: tuple[sessionmaker[Session], object],
) -> None:
    factory, _ = database
    tenant_id, actor_id, department_id = uuid4(), uuid4(), uuid4()
    _seed(factory, tenant_id, actor_id, department_id)
    adapter = FakeLLMAdapter(_understanding(permission=True))
    tool = MockServiceStatusTool()
    client, _workflow = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=department_id,
        adapter=adapter,
        tool=tool,
    )
    with client:
        response = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "permission-1"},
            json={"message": "CRM 提示权限不足", "department_id": str(uuid4())},
        )
    assert response.status_code == 422
    with client:
        response = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "permission-1"},
            json={"message": "CRM 提示权限不足"},
        )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["outcome"] == ServiceDeskOutcome.TICKET_CREATED.value
    assert payload["ticket_id"]
    assert payload["workflow_status"] == WorkflowExecutionStatus.WAITING_USER.value
    assert tool.call_count == 0
    with factory() as session:
        ticket = session.get(Ticket, UUID(payload["ticket_id"]))
        workflow = session.get(WorkflowExecution, UUID(payload["workflow_execution_id"]))
        assert ticket is not None and ticket.department_id == department_id
        assert workflow is not None and workflow.ticket_id == ticket.id
        assert session.scalar(select(func.count()).select_from(Ticket)) == 1


def test_unknown_software_and_clarification_route_without_tool_call(
    database: tuple[sessionmaker[Session], object],
) -> None:
    factory, _ = database
    tenant_id, actor_id, department_id = uuid4(), uuid4(), uuid4()
    _seed(factory, tenant_id, actor_id, department_id)
    tool = MockServiceStatusTool()

    unknown_client, _ = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=department_id,
        adapter=FakeLLMAdapter(_understanding(software="Payroll")),
        tool=tool,
    )
    with unknown_client:
        unknown = unknown_client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "unknown-1"},
            json={"message": "Payroll 打不开"},
        )
    assert unknown.status_code == 200
    assert unknown.json()["outcome"] == ServiceDeskOutcome.TICKET_CREATED.value
    assert tool.call_count == 0

    clarify_client, _ = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=department_id,
        adapter=FakeLLMAdapter(_understanding(software=None, clarify=True)),
        tool=tool,
    )
    with clarify_client:
        clarify = clarify_client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "clarify-1"},
            json={"message": "系统无法使用"},
        )
    assert clarify.status_code == 200
    assert clarify.json()["outcome"] == ServiceDeskOutcome.NEEDS_CLARIFICATION.value
    assert clarify.json()["ticket_id"] is None
    assert tool.call_count == 0


def test_outage_status_creates_a_ticket_after_read_only_tool_query(
    database: tuple[sessionmaker[Session], object],
) -> None:
    factory, _ = database
    tenant_id, actor_id, department_id = uuid4(), uuid4(), uuid4()
    _seed(factory, tenant_id, actor_id, department_id)
    adapter = FakeLLMAdapter(_understanding())
    tool = MockServiceStatusTool(
        catalog={
            "CRM": ServiceStatusResult(
                software_identifier="CRM",
                service_status=ServiceStatusCode.OUTAGE,
                availability=ServiceAvailability.OUTAGE,
                incident_summary="模拟目录记录服务中断",
                checked_at=datetime.now(UTC),
            )
        }
    )
    client, _ = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=department_id,
        adapter=adapter,
        tool=tool,
    )
    with client:
        response = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "outage-1"},
            json={"message": "CRM 无法访问"},
        )
    assert response.status_code == 200
    assert response.json()["outcome"] == ServiceDeskOutcome.TICKET_CREATED.value
    assert "模拟目录" in response.json()["response"]
    assert tool.call_count == 1
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(Ticket)) == 1
        ticket = session.get(Ticket, UUID(response.json()["ticket_id"]))
        assert ticket is not None
        assert "CRM 无法访问" in ticket.description
        assert "模拟目录" in ticket.description


def test_duplicate_post_replays_without_second_graph_ticket_or_tool_call(
    database: tuple[sessionmaker[Session], object],
) -> None:
    factory, _ = database
    tenant_id, actor_id, department_id = uuid4(), uuid4(), uuid4()
    _seed(factory, tenant_id, actor_id, department_id)
    adapter = FakeLLMAdapter(_understanding(permission=True))
    tool = MockServiceStatusTool()
    client, _ = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=department_id,
        adapter=adapter,
        tool=tool,
    )
    with client:
        first = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "replay-1"},
            json={"message": "CRM 权限不足"},
        )
        second = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "replay-1"},
            json={"message": "CRM 权限不足"},
        )
        conflict = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "replay-1"},
            json={"message": "这是不同的业务请求"},
        )
    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert adapter.call_count == 1
    assert tool.call_count == 0
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(Ticket)) == 1


def test_cross_tenant_get_is_not_found_and_untrusted_ids_are_forbidden(
    database: tuple[sessionmaker[Session], object],
) -> None:
    factory, _ = database
    tenant_id, actor_id, department_id = uuid4(), uuid4(), uuid4()
    _seed(factory, tenant_id, actor_id, department_id)
    client, _ = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=department_id,
        adapter=FakeLLMAdapter(_understanding(clarify=True, software=None)),
        tool=MockServiceStatusTool(),
    )
    with client:
        response = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "tenant-a"},
            json={"message": "请求帮助", "tenant_id": str(tenant_id)},
        )
    assert response.status_code == 422
    with client:
        response = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "tenant-a"},
            json={"message": "请求帮助"},
        )
    assert response.status_code == 200
    request_id = response.json()["request_id"]
    other_context = TenantContext(uuid4(), uuid4(), "development_config")
    client.app.dependency_overrides[
        __import__(
            "app.api.dependencies.tenant", fromlist=["get_tenant_context"]
        ).get_tenant_context
    ] = lambda: other_context
    with client:
        hidden = client.get(f"/api/v1/service-desk/requests/{request_id}")
    assert hidden.status_code == 404


def test_message_length_is_limited_and_missing_trusted_context_fails_closed(
    database: tuple[sessionmaker[Session], object],
) -> None:
    factory, engine = database
    tenant_id, actor_id, department_id = uuid4(), uuid4(), uuid4()
    _seed(factory, tenant_id, actor_id, department_id)
    client, _ = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=department_id,
        adapter=FakeLLMAdapter(_understanding()),
        tool=MockServiceStatusTool(),
    )
    with client:
        oversized = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "too-long"},
            json={"message": "x" * 4001},
        )
    assert oversized.status_code == 422
    assert "x" * 30 not in oversized.text

    settings = Settings(
        app_env="test",
        database_url=f"sqlite+pysqlite:///{engine.url.database}",
    )
    app = create_app(settings, engine_factory=lambda *_args, **_kwargs: engine)
    app.dependency_overrides[get_service_desk_agent] = lambda: None
    with TestClient(app) as unconfigured_client:
        response = unconfigured_client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "no-context"},
            json={"message": "CRM unavailable"},
        )
    assert response.status_code == 503
    assert response.json()["code"] == "TENANT_CONTEXT_UNAVAILABLE"


def test_duplicate_queued_post_returns_processing_without_running_graph(
    database: tuple[sessionmaker[Session], object],
) -> None:
    factory, _ = database
    tenant_id, actor_id, department_id = uuid4(), uuid4(), uuid4()
    _seed(factory, tenant_id, actor_id, department_id)
    context = TenantContext(tenant_id, actor_id, "development_config")
    with factory() as session:
        ServiceDeskIntakeService(session).accept_request(
            context=context,
            idempotency_key="queued-1",
            submitted_text="CRM 无法登录",
        )
    adapter = FakeLLMAdapter(_understanding())
    tool = MockServiceStatusTool()
    client, _ = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=department_id,
        adapter=adapter,
        tool=tool,
    )
    with client:
        response = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "queued-1"},
            json={"message": "CRM 无法登录"},
        )
    assert response.status_code == 202
    assert response.json()["outcome"] == ServiceDeskOutcome.PROCESSING.value
    assert adapter.call_count == 0
    assert tool.call_count == 0


def test_started_tool_ledger_returns_reconciliation_without_reexecution(
    database: tuple[sessionmaker[Session], object],
) -> None:
    factory, _ = database
    tenant_id, actor_id, department_id = uuid4(), uuid4(), uuid4()
    _seed(factory, tenant_id, actor_id, department_id)
    context = TenantContext(tenant_id, actor_id, "development_config")
    with factory() as session:
        intake = ServiceDeskIntakeService(session).accept_request(
            context=context,
            idempotency_key="started-1",
            submitted_text="CRM 无法登录",
        )
    with factory() as session:
        WorkflowExecutionService(session).transition(
            context=context,
            execution_id=intake.workflow.id,
            target=WorkflowExecutionStatus.RUNNING,
            expected_version=intake.workflow.version,
        )
    with factory() as session:
        ToolExecutionService(session).register_or_get(
            context=context,
            execution_id=intake.workflow.id,
            tool_name="query_service_status",
            idempotency_key=f"{intake.workflow.id}:service-status:v1",
            parameters={"software_identifier": "CRM"},
            operation_version="service-status-v1",
        )
    adapter = FakeLLMAdapter(_understanding())
    tool = MockServiceStatusTool()
    client, _ = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=department_id,
        adapter=adapter,
        tool=tool,
    )
    with client:
        response = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "started-1"},
            json={"message": "CRM 无法登录"},
        )
    assert response.status_code == 202
    assert response.json()["outcome"] == ServiceDeskOutcome.NEEDS_RECONCILIATION.value
    assert "不会自动重跑" in response.json()["response"]
    assert adapter.call_count == 0
    assert tool.call_count == 0
    with factory() as session:
        ledger = session.scalar(select(ToolExecution))
        assert ledger is not None and ledger.status is ToolExecutionStatus.STARTED


def test_llm_failure_is_persisted_and_missing_department_fails_closed(
    database: tuple[sessionmaker[Session], object],
) -> None:
    factory, _ = database
    tenant_id, actor_id, department_id = uuid4(), uuid4(), uuid4()
    _seed(factory, tenant_id, actor_id, department_id)
    client, _ = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=department_id,
        adapter=FakeLLMAdapter(error=RuntimeError("sensitive model error")),
        tool=MockServiceStatusTool(),
    )
    with client:
        failed = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "llm-failure"},
            json={"message": "CRM 无法登录"},
        )
        replay = client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "llm-failure"},
            json={"message": "CRM 无法登录"},
        )
    assert failed.status_code == replay.status_code == 200
    assert failed.json()["outcome"] == ServiceDeskOutcome.FAILED.value
    assert replay.json() == failed.json()
    assert "sensitive model error" not in failed.text

    missing_department_client, _ = _build_client(
        database,
        tenant_id=tenant_id,
        actor_id=actor_id,
        department_id=None,
        adapter=FakeLLMAdapter(_understanding(permission=True)),
        tool=MockServiceStatusTool(),
    )
    with missing_department_client:
        unavailable = missing_department_client.post(
            "/api/v1/service-desk/requests",
            headers={"Idempotency-Key": "missing-department"},
            json={"message": "CRM 需要开通权限"},
        )
    assert unavailable.status_code == 200
    assert unavailable.json()["outcome"] == ServiceDeskOutcome.FAILED.value
    assert unavailable.json()["ticket_id"] is None
    assert "TICKET_ROUTING_UNAVAILABLE" not in unavailable.text
