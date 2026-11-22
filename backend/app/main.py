"""FastAPI application factory and lifecycle."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from sqlalchemy.engine import Engine

from app.agent.factory import build_llm_adapter
from app.agent.llm import LLMAdapter
from app.api.v1.router import router as v1_router
from app.core.config import Settings, get_settings
from app.core.exceptions import install_exception_handlers
from app.core.logging_setup import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.db.session import create_database_engine, create_session_factory


def create_app(
    settings: Settings | None = None,
    *,
    engine_factory: Callable[..., Engine] | None = None,
) -> FastAPI:
    app_settings = settings or get_settings()
    configure_logging(app_settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        application = _
        engine = create_database_engine(app_settings, engine_factory=engine_factory)
        application.state.engine = engine
        llm_adapter: LLMAdapter | None = None
        if app_settings.llm_provider == "fake":
            llm_adapter = build_llm_adapter(app_settings)
            application.state.llm_adapter = llm_adapter
        elif app_settings.llm_provider == "openai_compatible":
            # Real provider must fail-closed if credentials/model are misconfigured
            llm_adapter = build_llm_adapter(app_settings)
            application.state.llm_adapter = llm_adapter

        try:
            application.state.session_factory = create_session_factory(engine)
            # Engine construction is lazy; startup does not require PostgreSQL availability.
            yield
        finally:
            try:
                if llm_adapter is not None:
                    close = getattr(llm_adapter, "aclose", None)
                    if callable(close):
                        await close()
            finally:
                if hasattr(application.state, "llm_adapter"):
                    del application.state.llm_adapter
                try:
                    engine.dispose()
                finally:
                    if hasattr(application.state, "engine"):
                        del application.state.engine
                    if hasattr(application.state, "session_factory"):
                        del application.state.session_factory

    application = FastAPI(
        title=app_settings.app_name,
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    application.state.settings = app_settings
    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Idempotency-Key"],
        expose_headers=["X-Request-ID"],
    )
    application.add_middleware(RequestContextMiddleware)
    application.include_router(v1_router, prefix=app_settings.api_v1_prefix)
    install_exception_handlers(application)

    demo_html_path = Path(__file__).resolve().parent / "static" / "demo" / "index.html"

    @application.get("/demo", response_class=HTMLResponse, include_in_schema=False)
    def serve_demo_console() -> HTMLResponse:
        if not demo_html_path.exists():
            return HTMLResponse("<h3>OpsPilot Demo Console Not Found</h3>", status_code=404)
        return HTMLResponse(demo_html_path.read_text(encoding="utf-8"))

    return application


app = create_app()
