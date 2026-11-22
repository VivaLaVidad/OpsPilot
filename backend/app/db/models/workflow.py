"""Durable workflow, approval, tool idempotency, and transactional outbox records."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.db.base import Base, TimestampMixin
from app.db.models.enums import (
    ApprovalStatus,
    OutboxStatus,
    ToolExecutionStatus,
    WorkflowExecutionStatus,
)
from app.db.models.types import JSON_VALUE, enum_type

if TYPE_CHECKING:
    from app.db.models.identity import User
    from app.db.models.tickets import Ticket


class WorkflowExecution(TimestampMixin, Base):
    """Persisted Agent run. This is the schema design's workflow_executions entity."""

    __tablename__ = "workflow_executions"
    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_workflow_executions_id_tenant"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_workflow_tenant_idempotency"),
        UniqueConstraint("tenant_id", "graph_thread_id", name="uq_workflow_tenant_graph_thread"),
        ForeignKeyConstraint(
            ["ticket_id", "tenant_id"],
            ["tickets.id", "tickets.tenant_id"],
            name="fk_workflow_executions_ticket_tenant_tickets",
            ondelete="RESTRICT",
        ),
        CheckConstraint("attempt >= 0", name="attempt_nonnegative"),
        CheckConstraint("version > 0", name="version_positive"),
        Index("ix_workflow_executions_state_lease", "state", "lease_until"),
        Index("ix_workflow_executions_tenant_ticket", "tenant_id", "ticket_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    ticket_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    requester_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    graph_thread_id: Mapped[str] = mapped_column(String(255), nullable=False)
    state: Mapped[WorkflowExecutionStatus] = mapped_column(
        enum_type(WorkflowExecutionStatus, "workflow_execution_status"),
        nullable=False,
        default=WorkflowExecutionStatus.QUEUED,
    )
    current_node: Mapped[str | None] = mapped_column(String(120))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    error_code: Mapped[str | None] = mapped_column(String(100))
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(128), nullable=False)

    __mapper_args__ = {"version_id_col": version}

    ticket: Mapped[Ticket | None] = relationship(back_populates="workflow_executions")
    requester: Mapped[User] = relationship(foreign_keys=[requester_id])
    checkpoints: Mapped[list[WorkflowCheckpoint]] = relationship(
        back_populates="execution", cascade="all, delete-orphan", passive_deletes=True
    )
    approval_requests: Mapped[list[ApprovalRequest]] = relationship(back_populates="execution")
    tool_executions: Mapped[list[ToolExecution]] = relationship(
        back_populates="execution", cascade="all, delete-orphan", passive_deletes=True
    )


class WorkflowCheckpoint(TimestampMixin, Base):
    __tablename__ = "workflow_checkpoints"
    __table_args__ = (
        UniqueConstraint("execution_id", "checkpoint_key", name="uq_workflow_checkpoints_key"),
        CheckConstraint("length(checkpoint_key) > 0", name="checkpoint_key_nonempty"),
        Index("ix_workflow_checkpoints_execution_created", "execution_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    execution_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workflow_executions.id", ondelete="CASCADE"), nullable=False
    )
    checkpoint_key: Mapped[str] = mapped_column(String(255), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON_VALUE, nullable=False)

    execution: Mapped[WorkflowExecution] = relationship(back_populates="checkpoints")


class ApprovalRequest(TimestampMixin, Base):
    __tablename__ = "approval_requests"
    __table_args__ = (
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint(
            "(status = 'PENDING' AND decided_at IS NULL) OR "
            "(status <> 'PENDING' AND decided_at IS NOT NULL)",
            name="decision_timestamp_matches_status",
        ),
        Index("ix_approval_requests_tenant_status", "tenant_id", "status"),
        Index("ix_approval_requests_approver_status", "approver_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    execution_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflow_executions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    ticket_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tickets.id", ondelete="RESTRICT")
    )
    approver_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[ApprovalStatus] = mapped_column(
        enum_type(ApprovalStatus, "approval_status"), nullable=False, default=ApprovalStatus.PENDING
    )
    action_summary: Mapped[str] = mapped_column(Text, nullable=False)
    decision_comment: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __mapper_args__ = {"version_id_col": version}

    execution: Mapped[WorkflowExecution] = relationship(back_populates="approval_requests")
    ticket: Mapped[Ticket | None] = relationship(back_populates="approval_requests")
    approver: Mapped[User] = relationship(foreign_keys=[approver_id])


class ToolExecution(TimestampMixin, Base):
    __tablename__ = "tool_executions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "tool_name",
            "idempotency_key",
            name="uq_tool_executions_tenant_tool_idempotency",
        ),
        ForeignKeyConstraint(
            ["execution_id", "tenant_id"],
            ["workflow_executions.id", "workflow_executions.tenant_id"],
            name="fk_tool_executions_execution_tenant_workflow_executions",
            ondelete="RESTRICT",
        ),
        CheckConstraint("length(tool_name) > 0", name="tool_name_nonempty"),
        Index("ix_tool_executions_status", "status"),
        Index("ix_tool_executions_execution_created", "execution_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    execution_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(160), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[ToolExecutionStatus] = mapped_column(
        enum_type(ToolExecutionStatus, "tool_execution_status"),
        nullable=False,
        default=ToolExecutionStatus.STARTED,
    )
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON_VALUE)
    error_code: Mapped[str | None] = mapped_column(String(100))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    execution: Mapped[WorkflowExecution] = relationship(back_populates="tool_executions")


class OutboxEvent(TimestampMixin, Base):
    """Minimal durable event row for committing approval decisions with work to publish."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "event_key", name="uq_outbox_tenant_event_key"),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        Index("ix_outbox_events_status_available", "status", "available_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    event_key: Mapped[str] = mapped_column(String(255), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(120), nullable=False)
    aggregate_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(160), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON_VALUE, nullable=False)
    status: Mapped[OutboxStatus] = mapped_column(
        enum_type(OutboxStatus, "outbox_status"), nullable=False, default=OutboxStatus.PENDING
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(100))
