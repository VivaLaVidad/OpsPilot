"""Tenant-scoped persistence operations for append-only audit records."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.audit import AuditLog


class AuditLogRepository:
    """Append-only audit log persistence and tenant-isolated retrieval."""

    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self._session = session
        self._tenant_id = tenant_id

    def create(
        self,
        *,
        actor_id: UUID | None,
        actor_snapshot: str | None = None,
        action: str,
        resource_type: str,
        resource_id: UUID,
        request_id: str | None = None,
        before_summary: dict[str, Any] | None = None,
        after_summary: dict[str, Any] | None = None,
    ) -> AuditLog:
        """Append a new audit log row within the caller's transaction."""
        log_entry = AuditLog(
            id=uuid4(),
            tenant_id=self._tenant_id,
            actor_id=actor_id,
            actor_snapshot=actor_snapshot[:200] if actor_snapshot else None,
            action=action[:120],
            resource_type=resource_type[:120],
            resource_id=resource_id,
            request_id=request_id[:128] if request_id else None,
            before_summary=before_summary,
            after_summary=after_summary,
        )
        self._session.add(log_entry)
        self._session.flush()
        return log_entry

    # Alias append to create to match append-only terminology across codebases
    append = create

    def list_by_resource(
        self,
        *,
        resource_type: str,
        resource_id: UUID,
        limit: int = 50,
    ) -> list[AuditLog]:
        """Query audit events for a specific resource under this tenant."""
        statement = (
            select(AuditLog)
            .where(
                AuditLog.tenant_id == self._tenant_id,
                AuditLog.resource_type == resource_type,
                AuditLog.resource_id == resource_id,
            )
            .order_by(AuditLog.created_at.asc())
            .limit(limit)
        )
        return list(self._session.scalars(statement).all())

    def list_by_request(
        self,
        *,
        request_id: str,
        limit: int = 50,
    ) -> list[AuditLog]:
        """Query audit events by request correlation ID under this tenant."""
        statement = (
            select(AuditLog)
            .where(
                AuditLog.tenant_id == self._tenant_id,
                AuditLog.request_id == request_id,
            )
            .order_by(AuditLog.created_at.asc())
            .limit(limit)
        )
        return list(self._session.scalars(statement).all())

    def list_by_tenant(
        self,
        *,
        limit: int = 50,
    ) -> list[AuditLog]:
        """Query recent audit events within this tenant."""
        statement = (
            select(AuditLog)
            .where(AuditLog.tenant_id == self._tenant_id)
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
        )
        return list(self._session.scalars(statement).all())
