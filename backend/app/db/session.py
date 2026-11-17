"""Per-application database resource and request-session helpers."""

from collections.abc import Callable, Generator

from fastapi import Request
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.session import sessionmaker as SessionFactory
from sqlalchemy.pool import QueuePool

from app.core.config import Settings


def create_database_engine(
    settings: Settings,
    *,
    engine_factory: Callable[..., Engine] | None = None,
) -> Engine:
    """Create a lazy Engine from one app's settings; no connection is opened here."""
    factory = engine_factory or create_engine
    url = make_url(settings.database_url)
    pool_options: dict[str, object] = {}
    if url.get_backend_name() == "sqlite":
        # SQLAlchemy 2.1's default in-memory SQLite pool rejects queue pool options.
        pool_options = {"poolclass": QueuePool, "connect_args": {"check_same_thread": False}}
    return factory(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        **pool_options,
    )


def create_session_factory(engine: Engine) -> SessionFactory[Session]:
    """Bind an independent Session factory to the supplied app-owned Engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db_session(request: Request) -> Generator[Session, None, None]:
    """Yield one request-scoped Session and close it on success or failure."""
    session_factory: SessionFactory[Session] = request.app.state.session_factory
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
