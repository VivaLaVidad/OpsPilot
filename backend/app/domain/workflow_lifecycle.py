"""Shared WorkflowExecution lifecycle rules and domain errors."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from app.db.models.enums import WorkflowExecutionStatus


class WorkflowExecutionNotFound(Exception):
    """The workflow execution does not exist in the caller's tenant scope."""


class WorkflowRequesterInvalid(Exception):
    """The trusted requester is missing, unavailable, inactive, or outside the tenant."""


class InvalidWorkflowExecutionTransition(Exception):
    """A requested workflow transition is not allowed from its current state."""


ALLOWED_WORKFLOW_TRANSITIONS: Final[
    Mapping[WorkflowExecutionStatus, frozenset[WorkflowExecutionStatus]]
] = MappingProxyType(
    {
        WorkflowExecutionStatus.QUEUED: frozenset(
            {
                WorkflowExecutionStatus.RUNNING,
                WorkflowExecutionStatus.CANCELLED,
                WorkflowExecutionStatus.FAILED,
            }
        ),
        WorkflowExecutionStatus.RUNNING: frozenset(
            {
                WorkflowExecutionStatus.WAITING_USER,
                WorkflowExecutionStatus.SUCCEEDED,
                WorkflowExecutionStatus.FAILED,
                WorkflowExecutionStatus.RETRYABLE,
                WorkflowExecutionStatus.CANCELLED,
            }
        ),
        WorkflowExecutionStatus.WAITING_USER: frozenset(
            {
                WorkflowExecutionStatus.RUNNING,
                WorkflowExecutionStatus.CANCELLED,
                WorkflowExecutionStatus.FAILED,
            }
        ),
        WorkflowExecutionStatus.RETRYABLE: frozenset(
            {
                WorkflowExecutionStatus.RUNNING,
                WorkflowExecutionStatus.CANCELLED,
                WorkflowExecutionStatus.FAILED,
            }
        ),
    }
)


def validate_workflow_transition(
    current: WorkflowExecutionStatus, target: WorkflowExecutionStatus
) -> None:
    """Raise the established domain error when a state edge is not allowed."""
    if target not in ALLOWED_WORKFLOW_TRANSITIONS.get(current, frozenset()):
        raise InvalidWorkflowExecutionTransition


def workflow_transition_increments_attempt(
    current: WorkflowExecutionStatus, target: WorkflowExecutionStatus
) -> bool:
    """Return whether this allowed edge starts a new execution attempt."""
    validate_workflow_transition(current, target)
    return target is WorkflowExecutionStatus.RUNNING and current in {
        WorkflowExecutionStatus.QUEUED,
        WorkflowExecutionStatus.RETRYABLE,
    }
