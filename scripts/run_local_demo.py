"""OpsPilot Local Interactive Demo and Seed Script.

Prepares a local SQLite database, idempotently provisions demo tenant records,
and boots the FastAPI application with web console and testing instructions.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path
from uuid import UUID

# Ensure backend directory is in sys.path
BASE_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = BASE_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.base import Base  # noqa: E402
from app.db.models.enums import UserStatus  # noqa: E402
from app.db.models.identity import Department, User  # noqa: E402
from app.knowledge.repository import KnowledgeRepository  # noqa: E402
from sqlalchemy import create_engine, event, select  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

DEFAULT_DEMO_TENANT_ID = UUID("00000000-0000-0000-0000-000000000001")
DEFAULT_DEMO_ACTOR_ID = UUID("00000000-0000-0000-0000-000000000002")
DEFAULT_DEMO_DEPARTMENT_ID = UUID("00000000-0000-0000-0000-000000000003")
DEFAULT_DEMO_DB_PATH = Path(tempfile.gettempdir()) / "opspilot_demo.db"


def create_demo_engine(db_path: Path | str | None = None) -> Engine:
    """Create a SQLite engine configured with foreign keys and immediate transactions."""
    if db_path is None or str(db_path) == ":memory:":
        url = "sqlite:///:memory:"
        engine = create_engine(
            url,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    else:
        path = Path(db_path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{path}"
        engine = create_engine(
            url,
            connect_args={"check_same_thread": False},
        )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(connection, _record) -> None:  # type: ignore[no-untyped-def]
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def seed_demo_environment(
    engine: Engine,
    *,
    tenant_id: UUID = DEFAULT_DEMO_TENANT_ID,
    actor_id: UUID = DEFAULT_DEMO_ACTOR_ID,
    department_id: UUID = DEFAULT_DEMO_DEPARTMENT_ID,
) -> dict[str, UUID]:
    """Idempotently create tables and seed default demo department and operator user."""
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    with factory() as session, session.begin():
        existing_dept = session.scalar(
            select(Department).where(
                Department.tenant_id == tenant_id, Department.id == department_id
            )
        )
        if existing_dept is None:
            dept = Department(
                id=department_id,
                tenant_id=tenant_id,
                name="IT Support Department",
            )
            session.add(dept)

        existing_user = session.scalar(
            select(User).where(User.tenant_id == tenant_id, User.id == actor_id)
        )
        if existing_user is None:
            user = User(
                id=actor_id,
                tenant_id=tenant_id,
                department_id=department_id,
                email="demo.operator@example.com",
                display_name="Demo Operator",
                status=UserStatus.ACTIVE,
            )
            session.add(user)

        # Seed enterprise IT-SOP standard operating procedure knowledge chunks
        KnowledgeRepository(session, tenant_id).seed_default_sops(department_id)

    return {
        "tenant_id": tenant_id,
        "actor_id": actor_id,
        "department_id": department_id,
    }


def print_banner(
    db_path: str,
    tenant_id: UUID,
    actor_id: UUID,
    department_id: UUID,
    host: str,
    port: int,
) -> None:
    print("=" * 78)
    print(" OpsPilot - Local Interactive Demo Environment (Milestone 2D.4 Ready)")
    print("=" * 78)
    print(f" Web Console:   http://{host}:{port}/demo")
    print(f" Swagger UI:    http://{host}:{port}/docs")
    print(f" ReDoc UI:      http://{host}:{port}/redoc")
    print(f" Database:      {db_path}")
    print(f" Demo Tenant:   {tenant_id}")
    print(f" Demo Operator: {actor_id}")
    print(f" IT Support:    {department_id}")
    print("-" * 78)
    print(" Quick Verification Steps (Run in another terminal):")
    print()
    print(" 1. Submit CRM Diagnostic Request (Tool Check + Auto Answer):")
    print(f'    curl -X POST "http://{host}:{port}/api/v1/service-desk/requests" \\')
    print('         -H "Content-Type: application/json" \\')
    print('         -H "X-Request-ID: demo-req-001" \\')
    print('         -H "Idempotency-Key: demo-req-001" \\')
    print('         -d \'{"message": "I cannot access CRM, please check if it is down."}\'')
    print()
    print(" 2. Submit Privilege Escalation Request (Triggers Ticket Fallback):")
    print(f'    curl -X POST "http://{host}:{port}/api/v1/service-desk/requests" \\')
    print('         -H "Content-Type: application/json" \\')
    print('         -H "X-Request-ID: demo-req-002" \\')
    print('         -H "Idempotency-Key: demo-req-002" \\')
    print('         -d \'{"message": "Requesting production database administrator privileges."}\'')
    print()
    print(" 3. Query Full Execution Trace (Correlation, Graph, Tool Ledger & Audit Logs):")
    print(f'    curl -X GET "http://{host}:{port}/api/v1/service-desk/requests/<REQUEST_ID>/trace"')
    print()
    print(" 4. Reconcile Interrupted/Stalled Request (Controlled Human-in-the-Loop):")
    print(
        f'    curl -X POST "http://{host}:{port}/api/v1/service-desk/requests/'
        '<REQUEST_ID>/reconcile" \\\n'
        '         -H "Content-Type: application/json" \\\n'
        '         -d \'{"resolution": "CONFIRM_TOOL_FAILED_AND_ESCALATE", '
        '"error_code": "EXTERNAL_TIMEOUT", "create_ticket": true}\''
    )
    print()
    print(" 5. IT-SOP Grounded RAG Search (Semantic + Tenant Isolated):")
    print(f'    curl -X GET "http://{host}:{port}/api/v1/knowledge/sops/search?query=VPN"')
    print()
    print(" 6. Model Context Protocol (MCP) Tools Discovery:")
    print(
        f'    curl -X POST "http://{host}:{port}/api/v1/mcp" \\\n'
        '         -H "Content-Type: application/json" \\\n'
        '         -d \'{"jsonrpc": "2.0", "id": "mcp-1", "method": "tools/list"}\''
    )
    print("=" * 78)


def main() -> None:
    parser = argparse.ArgumentParser(description="OpsPilot Local Interactive Demo")
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DEMO_DB_PATH),
        help="Path to SQLite demo DB (defaults to OS temporary directory to keep workspace clean)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind demo server")
    parser.add_argument("--port", type=int, default=8000, help="Port to bind demo server")
    parser.add_argument(
        "--no-serve", action="store_true", help="Seed DB only, do not launch uvicorn"
    )
    args = parser.parse_args()

    engine = create_demo_engine(args.db)
    seeds = seed_demo_environment(engine)
    print(f"[OpsPilot] Successfully provisioned SQLite schema and demo seeds at {args.db}")

    print_banner(
        db_path=args.db,
        tenant_id=seeds["tenant_id"],
        actor_id=seeds["actor_id"],
        department_id=seeds["department_id"],
        host=args.host,
        port=args.port,
    )

    if not args.no_serve:
        has_api_key = bool(os.environ.get("LLM_API_KEY") or os.environ.get("OPSPILOT_LLM_API_KEY"))
        if (
            os.environ.get("LLM_PROVIDER") == "openai_compatible"
            or os.environ.get("OPSPILOT_LLM_PROVIDER") == "openai_compatible"
        ) and not has_api_key:
            print(
                "\n[OpsPilot Demo Error] 启动失败：LLM_PROVIDER 设置为 'openai_compatible'，"
                "但未在环境变量中提供有效的 LLM_API_KEY。\n"
                "系统严格执行 Fail-Closed 策略，禁止静默回退。请设置 LLM_API_KEY，"
                "或显式配置 LLM_PROVIDER=fake 进行离线演示。\n"
            )
            sys.exit(1)

        try:
            import uvicorn
        except ImportError:
            print("[OpsPilot] uvicorn is not installed in the environment. Exiting.")
            sys.exit(1)

        db_url = f"sqlite:///{Path(args.db).resolve()}"
        os.environ["DATABASE_URL"] = db_url
        os.environ["DEVELOPMENT_TENANT_ID"] = str(seeds["tenant_id"])
        os.environ["DEVELOPMENT_ACTOR_ID"] = str(seeds["actor_id"])
        os.environ["IT_SUPPORT_DEPARTMENT_ID"] = str(seeds["department_id"])

        print(f"[OpsPilot] Starting Uvicorn on {args.host}:{args.port}...")
        uvicorn.run("app.main:app", host=args.host, port=args.port, reload=False)


if __name__ == "__main__":
    main()
