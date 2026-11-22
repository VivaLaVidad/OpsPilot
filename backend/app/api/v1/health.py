"""Liveness and dependency readiness endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database_errors import is_confirmed_database_disconnect
from app.db.session import get_db_session

router = APIRouter(tags=["health"])


@router.get("/health", summary="Process liveness")
def health() -> dict[str, str]:
    """Return process liveness without contacting external dependencies."""
    return {"status": "ok"}


@router.get("/ready", summary="Dependency readiness")
def readiness(session: Annotated[Session, Depends(get_db_session)]) -> dict[str, str]:
    """Return ready only after a real lightweight database query succeeds."""
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        if not is_confirmed_database_disconnect(exc):
            raise
        raise HTTPException(
            status_code=503,
            detail={"code": "DEPENDENCY_UNAVAILABLE", "message": "Database is unavailable"},
        ) from exc
    return {"status": "ready", "database": "ok"}
