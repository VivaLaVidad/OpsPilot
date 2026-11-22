from collections.abc import Generator
from typing import Any

from app.api.v1.health import router as health_router
from app.core.config import Settings
from app.core.exceptions import install_exception_handlers
from app.db.session import get_db_session
from app.main import create_app
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker


class TrackedSession:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.statements: list[str] = []
        self.closed = False

    def execute(self, statement: Any) -> object:
        self.statements.append(str(statement))
        if self.error is not None:
            raise self.error
        return object()

    def close(self) -> None:
        self.closed = True


class TrackedSessionFactory:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.sessions: list[TrackedSession] = []

    def __call__(self) -> TrackedSession:
        session = TrackedSession(error=self.error)
        self.sessions.append(session)
        return session


def make_test_app(factory: TrackedSessionFactory | None = None) -> FastAPI:
    application = FastAPI()
    application.include_router(health_router, prefix="/api/v1")
    install_exception_handlers(application)
    if factory is not None:

        def override_db() -> Generator[TrackedSession, None, None]:
            session = factory()
            try:
                yield session
            finally:
                session.close()

        application.dependency_overrides[get_db_session] = override_db
    return application


def test_health_is_successful_without_database_dependency() -> None:
    with TestClient(make_test_app()) as client:
        response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_executes_select_one_and_returns_ready_and_closes_session() -> None:
    factory = TrackedSessionFactory()
    with TestClient(make_test_app(factory)) as client:
        response = client.get("/api/v1/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "ok"}
    assert factory.sessions[0].statements == ["SELECT 1"]
    assert factory.sessions[0].closed


def test_database_error_returns_503_without_leaking_and_closes_session() -> None:
    factory = TrackedSessionFactory(
        OperationalError(
            "SELECT 1",
            {},
            RuntimeError("postgresql://user:secret@db/private"),
            connection_invalidated=True,
        )
    )
    with TestClient(make_test_app(factory)) as client:
        response = client.get("/api/v1/ready")
    assert response.status_code == 503
    assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"
    assert response.headers["X-Request-ID"] == response.json()["request_id"]
    assert "secret" not in response.text
    assert "postgresql" not in response.text
    assert factory.sessions[0].closed


def test_non_connection_database_error_is_not_misreported_as_503() -> None:
    factory = TrackedSessionFactory(SQLAlchemyError("query execution failed"))
    with TestClient(make_test_app(factory), raise_server_exceptions=False) as client:
        response = client.get("/api/v1/ready")
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_SERVER_ERROR"
    assert "query execution failed" not in response.text
    assert factory.sessions[0].closed


def test_unknown_readiness_error_is_500_not_503_and_closes_session() -> None:
    factory = TrackedSessionFactory(RuntimeError("private implementation detail"))
    with TestClient(make_test_app(factory), raise_server_exceptions=False) as client:
        response = client.get("/api/v1/ready")
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_SERVER_ERROR"
    assert "private implementation detail" not in response.text
    assert factory.sessions[0].closed


def test_app_instances_use_separate_engines_and_session_factories(
    monkeypatch: Any, tmp_path: Any
) -> None:
    disposed: list[Engine] = []
    original_dispose = Engine.dispose

    def track_dispose(engine: Engine, *args: Any, **kwargs: Any) -> None:
        disposed.append(engine)
        original_dispose(engine, *args, **kwargs)

    monkeypatch.setattr(Engine, "dispose", track_dispose)
    settings_a = Settings(database_url=f"sqlite:///{tmp_path / 'a.db'}")
    settings_b = Settings(database_url=f"sqlite:///{tmp_path / 'b.db'}")
    app_a = create_app(settings_a)
    app_b = create_app(settings_b)

    with TestClient(app_a) as client_a:
        engine_a = app_a.state.engine
        factory_a = app_a.state.session_factory
        assert client_a.get("/api/v1/ready").status_code == 200
        with TestClient(app_b) as client_b:
            engine_b = app_b.state.engine
            factory_b = app_b.state.session_factory
            assert engine_a is not engine_b
            assert engine_a.url.database.endswith("a.db")
            assert engine_b.url.database.endswith("b.db")
            assert factory_a is not factory_b
            assert factory_a.kw["bind"] is engine_a
            assert factory_b.kw["bind"] is engine_b
            assert client_b.get("/api/v1/ready").status_code == 200
        assert engine_b in disposed
        assert engine_a not in disposed
        assert client_a.get("/api/v1/ready").status_code == 200
    assert engine_a in disposed


def test_database_dependency_creates_a_fresh_session_for_each_request(
    monkeypatch: Any, tmp_path: Any
) -> None:
    created: list[Session] = []
    closed: list[Session] = []

    class ObservedSession(Session):
        def close(self) -> None:
            closed.append(self)
            super().close()

    app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'session.db'}"))
    with TestClient(app) as client:
        app.state.session_factory = sessionmaker(
            bind=app.state.engine, class_=ObservedSession, expire_on_commit=False
        )
        original_factory = app.state.session_factory

        def tracked_factory() -> Session:
            session = original_factory()
            created.append(session)
            return session

        app.state.session_factory = tracked_factory
        assert client.get("/api/v1/ready").status_code == 200
        assert client.get("/api/v1/ready").status_code == 200
    assert len(created) == 2
    assert created[0] is not created[1]
    assert created == closed


def test_lifespan_disposes_engine_when_session_factory_creation_fails(
    monkeypatch: Any, tmp_path: Any
) -> None:
    created_engines: list[Engine] = []
    disposed: list[Engine] = []
    original_factory = create_engine

    def engine_factory(*args: Any, **kwargs: Any) -> Engine:
        engine = original_factory(*args, **kwargs)
        created_engines.append(engine)
        original_dispose = engine.dispose

        def dispose(*dispose_args: Any, **dispose_kwargs: Any) -> None:
            disposed.append(engine)
            original_dispose(*dispose_args, **dispose_kwargs)

        engine.dispose = dispose  # type: ignore[method-assign]
        return engine

    import app.main as main_module

    def fail_session_factory(_: Engine) -> Any:
        raise RuntimeError("session factory initialization failed")

    monkeypatch.setattr(main_module, "create_session_factory", fail_session_factory)
    app = create_app(
        Settings(database_url=f"sqlite:///{tmp_path / 'cleanup.db'}"),
        engine_factory=engine_factory,
    )
    try:
        with TestClient(app):
            pass
    except RuntimeError:
        pass
    assert len(created_engines) == 1
    assert disposed == created_engines


def test_lifespan_clears_app_state_even_if_engine_dispose_raises(tmp_path: Any) -> None:
    def failing_dispose_engine(*args: Any, **kwargs: Any) -> Engine:
        engine = create_engine(*args, **kwargs)

        def fail_dispose() -> None:
            raise RuntimeError("dispose failed")

        engine.dispose = fail_dispose  # type: ignore[method-assign]
        return engine

    app = create_app(
        Settings(database_url=f"sqlite:///{tmp_path / 'dispose-error.db'}"),
        engine_factory=failing_dispose_engine,
    )
    try:
        with TestClient(app):
            pass
    except RuntimeError as exc:
        assert str(exc) == "dispose failed"
    else:
        raise AssertionError("Engine dispose error should propagate")
    assert not hasattr(app.state, "engine")
    assert not hasattr(app.state, "session_factory")


def test_configured_api_prefix_is_applied() -> None:
    app = create_app(Settings(api_v1_prefix="/custom/v1"))
    with TestClient(app) as client:
        response = client.get("/custom/v1/health")
    assert response.status_code == 200


def test_cors_is_allowlisted_and_openapi_is_available() -> None:
    app = create_app(Settings(cors_origins=["https://console.example"]))
    with TestClient(app) as client:
        schema = client.get("/openapi.json")
        allowed = client.options(
            "/api/v1/health",
            headers={"Origin": "https://console.example", "Access-Control-Request-Method": "GET"},
        )
        rejected = client.options(
            "/api/v1/health",
            headers={"Origin": "https://attacker.example", "Access-Control-Request-Method": "GET"},
        )
    assert schema.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "https://console.example"
    assert "access-control-allow-origin" not in rejected.headers


def test_http_5xx_and_unapproved_4xx_detail_are_not_exposed() -> None:
    app = FastAPI()

    @app.get("/failure")
    def failure() -> None:
        raise HTTPException(status_code=500, detail="password=super-secret")

    @app.get("/not-found")
    def not_found() -> None:
        raise HTTPException(status_code=404, detail="internal dsn=postgresql://secret")

    install_exception_handlers(app)
    with TestClient(app) as client:
        failure_response = client.get("/failure")
        not_found_response = client.get("/not-found")
    assert failure_response.status_code == 500
    assert "super-secret" not in failure_response.text
    assert not_found_response.status_code == 404
    assert not_found_response.json()["message"] == "Not found"
    assert "postgresql" not in not_found_response.text
