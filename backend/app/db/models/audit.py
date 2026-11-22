"""Append-only application audit rows."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy.orm import Mapped, ORMExecuteState, mapped_column
from sqlalchemy.orm import Session as ORMSession
from sqlalchemy.types import Uuid

from app.db.base import Base
from app.db.models.types import JSON_VALUE


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_resource_created", "resource_type", "resource_id", "created_at"),
        Index("ix_audit_logs_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    actor_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    actor_snapshot: Mapped[str | None] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(120), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(120), nullable=False)
    resource_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(128))
    before_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON_VALUE)
    after_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON_VALUE)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


def _reject_audit_mutation(*_args: Any, **_kwargs: Any) -> None:
    raise ValueError("AuditLog rows are append-only")


def _reject_bulk_audit_mutation(state: ORMExecuteState) -> None:
    statement = state.statement
    table = getattr(statement, "table", None)
    if (
        (state.is_update or state.is_delete)
        and table is not None
        and table.metadata is AuditLog.metadata
        and table.name == AuditLog.__tablename__
    ):
        raise ValueError("AuditLog rows are append-only")


sqlalchemy_event.listen(AuditLog, "before_update", _reject_audit_mutation)
sqlalchemy_event.listen(AuditLog, "before_delete", _reject_audit_mutation)
sqlalchemy_event.listen(ORMSession, "do_orm_execute", _reject_bulk_audit_mutation)
