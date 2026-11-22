"""Business errors for tenant-aware workflow and tool execution services."""

from app.domain.workflow_lifecycle import (
    InvalidWorkflowExecutionTransition as InvalidWorkflowExecutionTransition,
)
from app.domain.workflow_lifecycle import (
    WorkflowExecutionNotFound as WorkflowExecutionNotFound,
)
from app.domain.workflow_lifecycle import (
    WorkflowRequesterInvalid as WorkflowRequesterInvalid,
)


class ToolExecutionServiceError(Exception):
    """Base class for expected tool execution business errors."""


class ToolExecutionNotFound(ToolExecutionServiceError):
    """The tool execution does not exist in the caller's tenant scope."""


class IdempotencyConflict(ToolExecutionServiceError):
    """An idempotency key was reused for a semantically different request."""


class ConcurrentExecutionUpdate(ToolExecutionServiceError):
    """A concurrent transaction changed an execution while it was being updated."""


class InvalidToolExecutionTransition(ToolExecutionServiceError):
    """A requested outcome is not a legal transition from the current state."""


class ReconciliationError(Exception):
    """Base class for reconciliation domain errors."""


class ReconciliationConflict(ReconciliationError):
    """The request state or outcome conflicts with the reconciliation resolution."""


class ReconciliationNotRequired(ReconciliationError):
    """The request is not in a state that requires reconciliation."""
