"""Import all mapped entities so Base.metadata and Alembic see the complete schema."""

from app.db.models.audit import AuditLog
from app.db.models.enums import (
    ApprovalStatus,
    DocumentStatus,
    OutboxStatus,
    ServiceDeskOutcome,
    TicketMessageKind,
    TicketPriority,
    TicketStatus,
    ToolExecutionStatus,
    UserStatus,
    WorkflowExecutionStatus,
)
from app.db.models.identity import Department, Permission, Role, RolePermission, User, UserRole
from app.db.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.db.models.service_desk import ServiceDeskRequest
from app.db.models.tickets import Ticket, TicketAssignment, TicketMessage
from app.db.models.workflow import (
    ApprovalRequest,
    OutboxEvent,
    ToolExecution,
    WorkflowCheckpoint,
    WorkflowExecution,
)

__all__ = [
    "ApprovalRequest",
    "ApprovalStatus",
    "AuditLog",
    "Department",
    "DocumentStatus",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "OutboxEvent",
    "OutboxStatus",
    "Permission",
    "Role",
    "RolePermission",
    "ServiceDeskRequest",
    "ServiceDeskOutcome",
    "Ticket",
    "TicketAssignment",
    "TicketMessage",
    "TicketMessageKind",
    "TicketPriority",
    "TicketStatus",
    "ToolExecution",
    "ToolExecutionStatus",
    "User",
    "UserRole",
    "UserStatus",
    "WorkflowCheckpoint",
    "WorkflowExecution",
    "WorkflowExecutionStatus",
]
