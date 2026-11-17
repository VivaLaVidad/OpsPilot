"""FastAPI application factory and lifecycle."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.engine import Engine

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
        try:
            application.state.session_factory = create_session_factory(engine)
            # Engine construction is lazy; startup does not require PostgreSQL availability.
            yield
        finally:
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
    return application


app = create_app()
