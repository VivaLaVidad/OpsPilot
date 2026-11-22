"""Persisted employee requests for the IT service desk intake flow."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.db.base import Base, TimestampMixin


class ServiceDeskRequest(TimestampMixin, Base):
    """An immutable snapshot of a user-submitted service desk request."""

    __tablename__ = "service_desk_requests"
    __table_args__ = (
        ForeignKeyConstraint(
            ["requester_id", "tenant_id"],
            ["users.id", "users.tenant_id"],
            name="fk_service_desk_requests_requester_tenant_users",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workflow_execution_id", "tenant_id"],
            ["workflow_executions.id", "workflow_executions.tenant_id"],
            name="fk_service_desk_requests_workflow_tenant_executions",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["ticket_id", "tenant_id"],
            ["tickets.id", "tickets.tenant_id"],
            name="fk_service_desk_requests_ticket_tenant_tickets",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "tenant_id", "workflow_execution_id", name="uq_service_desk_request_workflow"
        ),
        CheckConstraint(
            "length(submitted_text) BETWEEN 1 AND 4000 AND length(trim(submitted_text)) > 0",
            name="submitted_text_length",
        ),
        CheckConstraint("length(request_hash) = 64", name="request_hash_sha256_length"),
        CheckConstraint(
            "(outcome IS NULL AND result_text IS NULL) OR "
            "(outcome IS NOT NULL AND result_text IS NOT NULL)",
            name="result_fields_consistent",
        ),
        CheckConstraint(
            "outcome IS NULL OR outcome IN "
            "('ANSWERED', 'NEEDS_CLARIFICATION', 'TICKET_CREATED', 'PROCESSING', "
            "'NEEDS_RECONCILIATION', 'FAILED')",
            name="outcome_allowed",
        ),
        CheckConstraint(
            "(outcome IN ('PROCESSING', 'NEEDS_RECONCILIATION') AND completed_at IS NULL) OR "
            "(outcome NOT IN ('PROCESSING', 'NEEDS_RECONCILIATION') AND completed_at IS NOT NULL) "
            "OR outcome IS NULL",
            name="completion_time_matches_outcome",
        ),
        Index("ix_service_desk_requests_tenant_created", "tenant_id", "created_at"),
        Index(
            "ix_service_desk_requests_tenant_outcome_created",
            "tenant_id",
            "outcome",
            "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    requester_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    submitted_text: Mapped[str] = mapped_column(Text, nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    workflow_execution_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(40))
    result_text: Mapped[str | None] = mapped_column(Text)
    ticket_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
