"""Unit and integration tests for Model Context Protocol (MCP) server, client, and API."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from app.api.dependencies.tenant import get_tenant_context
from app.core.config import Settings
from app.db.base import Base
from app.db.models.audit import AuditLog
from app.db.models.enums import UserStatus
from app.db.models.identity import Department, User
from app.knowledge.repository import KnowledgeRepository
from app.main import create_app
from app.mcp.client import LocalMCPClient
from app.mcp.server import OpsPilotMCPServer
from app.security.tenant import TenantContext
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture
def test_db(tmp_path):
    database_path = tmp_path / "test-mcp.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{database_path}",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def do_connect(dbapi_connection, _):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @event.listens_for(engine, "begin")
    def begin_sqlite_transaction(connection):
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        yield factory, engine
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_mcp_lifecycle_and_tools_list(test_db):
    factory, _ = test_db
    tenant_id = uuid4()

    with factory() as session:
        server = OpsPilotMCPServer(session, tenant_id)
        client = LocalMCPClient(server)

        # 1. Initialize
        init_res = client.initialize()
        assert init_res.protocolVersion == "2024-11-05"
        assert init_res.serverInfo.name == "opspilot-mcp-server"

        # 2. Ping
        assert client.ping() is True

        # 3. List tools
        tools = client.list_tools()
        names = [t.name for t in tools]
        assert "query_service_status" in names
        assert "search_it_sop" in names
        assert "grounded_it_answer" in names


def test_mcp_tool_execution(test_db):
    factory, _ = test_db
    tenant_id = uuid4()
    dept_id = uuid4()

    with factory() as session, session.begin():
        session.add(Department(id=dept_id, tenant_id=tenant_id, name="IT Dept"))
        KnowledgeRepository(session, tenant_id).seed_default_sops(dept_id)

    with factory() as session:
        server = OpsPilotMCPServer(session, tenant_id)
        client = LocalMCPClient(server)

        # 1. Call query_service_status
        status_res = client.call_tool("query_service_status", {"software_identifier": "CRM"})
        assert status_res.isError is False
        assert len(status_res.content) == 1
        crm_data = json.loads(status_res.content[0].text)
        assert crm_data["software_identifier"] == "CRM"
        assert crm_data["availability"] == "AVAILABLE"

        # 2. Call invalid software identifier
        invalid_res = client.call_tool(
            "query_service_status", {"software_identifier": "INVALID_APP"}
        )
        assert invalid_res.isError is True
        assert "Unsupported software identifier" in invalid_res.content[0].text

        # 3. Call search_it_sop
        search_res = client.call_tool("search_it_sop", {"query": "VPN 客户端", "limit": 2})
        assert search_res.isError is False
        search_data = json.loads(search_res.content[0].text)
        assert len(search_data) >= 1
        assert "VPN" in search_data[0]["title"]

        # 4. Call grounded_it_answer
        ans_res = client.call_tool("grounded_it_answer", {"query": "如何申请 Figma 编辑权限？"})
        assert ans_res.isError is False
        ans_data = json.loads(ans_res.content[0].text)
        assert ans_data["has_grounding"] is True
        assert len(ans_data["citations"]) >= 1

        # 5. Call unknown tool
        unknown_res = client.call_tool("nonexistent_tool", {})
        assert unknown_res.isError is True
        assert "Unknown tool" in unknown_res.content[0].text


def test_mcp_http_endpoint(test_db):
    factory, engine = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()

    with factory() as session, session.begin():
        session.add(Department(id=dept_id, tenant_id=tenant_id, name="IT Dept"))
        KnowledgeRepository(session, tenant_id).seed_default_sops(dept_id)

    settings = Settings(
        app_env="test",
        app_name="OpsPilot MCP Test",
        database_url=f"sqlite+pysqlite:///{engine.url.database}",
        development_tenant_id=tenant_id,
        development_actor_id=actor_id,
        it_support_department_id=dept_id,
    )
    app = create_app(settings, engine_factory=lambda *a, **kw: engine)
    context = TenantContext(tenant_id=tenant_id, actor_id=actor_id, source="development_config")
    app.dependency_overrides[get_tenant_context] = lambda: context

    client = TestClient(app)
    with client:
        # 1. Initialize via HTTP
        resp = client.post(
            "/api/v1/mcp", json={"jsonrpc": "2.0", "id": "req-1", "method": "initialize"}
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["result"]["serverInfo"]["name"] == "opspilot-mcp-server"

        # 2. Tools list via HTTP
        resp = client.post(
            "/api/v1/mcp", json={"jsonrpc": "2.0", "id": "req-2", "method": "tools/list"}
        )
        assert resp.status_code == 200
        tools = resp.json()["result"]["tools"]
        assert len(tools) == 3

        # 3. Tools call via HTTP
        resp = client.post(
            "/api/v1/mcp",
            json={
                "jsonrpc": "2.0",
                "id": "req-3",
                "method": "tools/call",
                "params": {
                    "name": "query_service_status",
                    "arguments": {"software_identifier": "CRM"},
                },
            },
        )
        assert resp.status_code == 200
        call_res = resp.json()["result"]
        assert call_res["isError"] is False
        status_info = json.loads(call_res["content"][0]["text"])
        assert status_info["software_identifier"] == "CRM"

        # 4. Unknown method
        resp = client.post(
            "/api/v1/mcp", json={"jsonrpc": "2.0", "id": "req-4", "method": "invalid/method"}
        )
        assert resp.status_code == 200
        assert resp.json()["error"]["code"] == -32601


def test_mcp_invalid_jsonrpc_protocol_errors(test_db):
    factory, _ = test_db
    tenant_id = uuid4()

    with factory() as session:
        server = OpsPilotMCPServer(session, tenant_id)

        # 1. Missing method in payload
        resp1 = server.handle_request({"jsonrpc": "2.0", "id": "err-1"})
        assert resp1.error is not None
        assert resp1.error.code == -32600
        assert "Invalid Request" in resp1.error.message

        # 2. Unknown method
        resp2 = server.handle_request({"jsonrpc": "2.0", "id": "err-2", "method": "nonexistent"})
        assert resp2.error is not None
        assert resp2.error.code == -32601
        assert "not found" in resp2.error.message


def test_mcp_invalid_tool_parameters(test_db):
    factory, _ = test_db
    tenant_id = uuid4()

    with factory() as session:
        server = OpsPilotMCPServer(session, tenant_id)
        client = LocalMCPClient(server)

        # 1. Call search_it_sop without query
        res1 = client.call_tool("search_it_sop", {})
        assert res1.isError is True
        assert "Missing 'query'" in res1.content[0].text

        # 2. Call grounded_it_answer without query
        res2 = client.call_tool("grounded_it_answer", {})
        assert res2.isError is True
        assert "Missing 'query'" in res2.content[0].text


def test_mcp_cross_tenant_isolation(test_db):
    factory, _ = test_db
    tenant_a = uuid4()
    tenant_b = uuid4()
    dept_a = uuid4()

    with factory() as session, session.begin():
        session.add(Department(id=dept_a, tenant_id=tenant_a, name="Dept A"))
        KnowledgeRepository(session, tenant_a).seed_default_sops(dept_a)

    with factory() as session:
        # Tenant B runs search_it_sop
        server_b = OpsPilotMCPServer(session, tenant_b)
        client_b = LocalMCPClient(server_b)
        res_b = client_b.call_tool("search_it_sop", {"query": "VPN 证书", "limit": 5})
        assert res_b.isError is False
        results = json.loads(res_b.content[0].text)
        assert len(results) == 0


def test_mcp_audit_log_generation(test_db):
    factory, _ = test_db
    tenant_id = uuid4()
    actor_id = uuid4()
    dept_id = uuid4()

    with factory() as session, session.begin():
        session.add(Department(id=dept_id, tenant_id=tenant_id, name="IT Dept"))
        session.add(
            User(
                id=actor_id,
                tenant_id=tenant_id,
                department_id=dept_id,
                email="mcp.user@example.com",
                display_name="MCP User",
                status=UserStatus.ACTIVE,
            )
        )

    with factory() as session, session.begin():
        server = OpsPilotMCPServer(session, tenant_id, actor_id=actor_id)
        client = LocalMCPClient(server)
        call_res = client.call_tool("query_service_status", {"software_identifier": "CRM"})
        assert call_res.isError is False

    with factory() as session:
        audit_row = session.scalar(
            select(AuditLog).where(
                AuditLog.tenant_id == tenant_id,
                AuditLog.action == "mcp.tool_call.query_service_status",
            )
        )
        assert audit_row is not None
        assert audit_row.actor_id == actor_id
        assert audit_row.resource_type == "mcp_tool"
        assert audit_row.after_summary == {"is_error": False}


def test_mcp_repeated_requests_stability(test_db):
    factory, _ = test_db
    tenant_id = uuid4()

    with factory() as session:
        server = OpsPilotMCPServer(session, tenant_id)
        client = LocalMCPClient(server)

        # Repeated calls to ping
        assert client.ping() is True
        assert client.ping() is True

        # Repeated calls to query_service_status
        r1 = client.call_tool("query_service_status", {"software_identifier": "CRM"})
        r2 = client.call_tool("query_service_status", {"software_identifier": "CRM"})
        assert r1.isError is False
        assert r2.isError is False
        d1 = json.loads(r1.content[0].text)
        d2 = json.loads(r2.content[0].text)
        assert "checked_at" in d1 and "checked_at" in d2
        assert {k: v for k, v in d1.items() if k != "checked_at"} == {
            k: v for k, v in d2.items() if k != "checked_at"
        }
