"""LangGraph single-agent workflow for the local service desk diagnostic slice."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session, sessionmaker

from app.agent.service import (
    AccessIssueUnderstandingService,
    UnderstandingAuthError,
    UnderstandingConnectionError,
    UnderstandingEmptyResponse,
    UnderstandingInvalidOutput,
    UnderstandingProviderError,
    UnderstandingRateLimit,
    UnderstandingTimeout,
    UnderstandingUnavailable,
)
from app.agent.tools.execution import (
    ServiceStatusExecutionError,
    ServiceStatusToolExecutor,
)
from app.agent.tools.service_status import (
    MockServiceStatusTool,
    ServiceStatusQuery,
    ServiceStatusResult,
    ServiceStatusTool,
    SoftwareId,
    canonical_software_id,
)
from app.db.models.enums import ToolExecutionStatus, WorkflowExecutionStatus
from app.domain.workflow_lifecycle import (
    WorkflowExecutionNotFound,
    WorkflowRequesterInvalid,
)
from app.repositories.service_desk_request import ServiceDeskRequestRepository
from app.security.tenant import TenantContext
from app.services.exceptions import (
    ConcurrentExecutionUpdate,
    IdempotencyConflict,
    InvalidWorkflowExecutionTransition,
)
from app.services.workflow_execution import (
    WorkflowExecutionReceipt,
    WorkflowExecutionService,
)

MINIMUM_CONFIDENCE = 0.65
RouteDecision = Literal[
    "QUERY_STATUS",
    "NEEDS_CLARIFICATION",
    "MANUAL_SUPPORT_REQUIRED",
    "UNSUPPORTED_SOFTWARE",
    "FAILED",
]


class AgentState(TypedDict, total=False):
    """Ephemeral graph data; trusted IDs originate from context or tenant-scoped rows."""

    service_desk_request_id: UUID
    tenant_id: UUID
    tenant_context_source: Literal["development_config", "verified_auth"]
    requester_id: UUID | None
    workflow_execution_id: UUID | None
    graph_thread_id: str | None
    workflow_version: int | None
    workflow_status: WorkflowExecutionStatus | None
    workflow_started: bool
    defer_workflow_finalization: bool
    request_text: str
    understanding: dict[str, object] | None
    route_decision: RouteDecision
    canonical_software_id: SoftwareId | None
    tool_result: dict[str, object] | None
    tool_execution_id: UUID | None
    clarification_required: bool
    error_code: str | None
    error_message: str | None
    outcome: str
    final_response: str


@dataclass(frozen=True, slots=True)
class AgentWorkflowResult:
    service_desk_request_id: UUID
    workflow_execution_id: UUID | None
    workflow_status: WorkflowExecutionStatus | None
    workflow_version: int | None
    workflow_started: bool
    outcome: str
    final_response: str
    tool_execution_id: UUID | None
    error_code: str | None
    route_decision: RouteDecision
    understanding: dict[str, object] | None = None


class _WorkflowNoLongerRunning(Exception):
    """A concurrent transition invalidated this graph's authority to continue."""


class ServiceDeskAgentWorkflow:
    """Run one bounded graph without a checkpoint or hidden model/tool loop."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session] | Callable[[], Session],
        understanding_service: AccessIssueUnderstandingService,
        service_status_tool: ServiceStatusTool | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._understanding_service = understanding_service
        self._status_tool = service_status_tool or MockServiceStatusTool()
        self._tool_executor = ServiceStatusToolExecutor(
            session_factory=session_factory,
            tool=self._status_tool,
        )
        self._graph = self._build_graph()

    def graph(self):  # type: ignore[no-untyped-def]
        """Expose the compiled graph for inspection and Mermaid workflow diagrams."""
        return self._graph

    async def aclose(self) -> None:
        await self._understanding_service.aclose()

    async def run(
        self,
        context: TenantContext,
        service_desk_request_id: UUID,
        *,
        defer_finalization: bool = False,
    ) -> AgentWorkflowResult:
        initial_state: AgentState = {
            "service_desk_request_id": service_desk_request_id,
            "tenant_id": context.tenant_id,
            "tenant_context_source": context.source,
            "requester_id": context.actor_id,
            "workflow_execution_id": None,
            "graph_thread_id": None,
            "workflow_version": None,
            "workflow_status": None,
            "workflow_started": False,
            "defer_workflow_finalization": defer_finalization,
            "request_text": "",
            "understanding": None,
            "route_decision": "FAILED",
            "canonical_software_id": None,
            "tool_result": None,
            "tool_execution_id": None,
            "clarification_required": False,
            "error_code": None,
            "error_message": None,
            "outcome": "FAILED",
            "final_response": "请求未能安全完成，请联系 IT 支持人员。",
        }
        result = await self._graph.ainvoke(
            initial_state,
            config={
                "recursion_limit": 10,
                "metadata": {"service": "opspilot-service-desk"},
            },
        )
        return AgentWorkflowResult(
            service_desk_request_id=result["service_desk_request_id"],
            workflow_execution_id=result.get("workflow_execution_id"),
            workflow_status=result.get("workflow_status"),
            workflow_version=result.get("workflow_version"),
            workflow_started=result.get("workflow_started", False),
            outcome=result.get("outcome", "FAILED"),
            final_response=result.get("final_response", "请求未能安全完成。"),
            tool_execution_id=result.get("tool_execution_id"),
            error_code=result.get("error_code"),
            route_decision=result.get("route_decision", "FAILED"),
            understanding=result.get("understanding"),
        )

    def _build_graph(self):  # type: ignore[no-untyped-def]
        builder = StateGraph(AgentState)
        builder.add_node("load_request", self._load_request)
        builder.add_node("understand", self._understand)
        builder.add_node("route", self._route)
        builder.add_node("query_service_status", self._query_service_status)
        builder.add_node("compose_result", self._compose_result)
        builder.add_node("finalize_workflow", self._finalize_workflow)
        builder.add_edge(START, "load_request")
        builder.add_conditional_edges(
            "load_request",
            self._after_load,
            {"understand": "understand", "compose_result": "compose_result"},
        )
        builder.add_conditional_edges(
            "understand",
            self._after_understanding,
            {"route": "route", "compose_result": "compose_result"},
        )
        builder.add_conditional_edges(
            "route",
            self._after_route,
            {"query_service_status": "query_service_status", "compose_result": "compose_result"},
        )
        builder.add_edge("query_service_status", "compose_result")
        builder.add_edge("compose_result", "finalize_workflow")
        builder.add_edge("finalize_workflow", END)
        return builder.compile()

    def _load_request(self, state: AgentState) -> dict[str, object]:
        tenant_id = state["tenant_id"]
        actor_id = state.get("requester_id")
        request_id = state["service_desk_request_id"]
        if actor_id is None:
            return self._load_failure("REQUEST_NOT_FOUND")
        try:
            with self._session_factory() as session:
                request = ServiceDeskRequestRepository(session, tenant_id).get(request_id)
                if request is None or request.requester_id != actor_id:
                    return self._load_failure("REQUEST_NOT_FOUND")
                workflow_id = request.workflow_execution_id
                request_text = request.submitted_text

            context = TenantContext(
                tenant_id, actor_id, state.get("tenant_context_source", "development_config")
            )
            with self._session_factory() as session:
                workflow = WorkflowExecutionService(session).get(
                    context=context, execution_id=workflow_id
                )
            if workflow.requester_id != actor_id:
                return self._load_failure("REQUEST_NOT_FOUND")
            if workflow.state is not WorkflowExecutionStatus.QUEUED:
                return {
                    "workflow_execution_id": workflow.id,
                    "graph_thread_id": workflow.graph_thread_id,
                    "workflow_version": workflow.version,
                    "workflow_status": workflow.state,
                    "error_code": "WORKFLOW_STATE_CONFLICT",
                    "error_message": "Workflow is not queued for a new run.",
                }
            running = self._transition(
                context=context,
                execution_id=workflow.id,
                expected_version=workflow.version,
                target=WorkflowExecutionStatus.RUNNING,
            )
            return {
                "workflow_execution_id": running.id,
                "graph_thread_id": workflow.graph_thread_id,
                "workflow_version": running.version,
                "workflow_status": running.state,
                "workflow_started": True,
                "request_text": request_text,
            }
        except (WorkflowExecutionNotFound, WorkflowRequesterInvalid):
            return self._load_failure("REQUEST_NOT_FOUND")
        except (ConcurrentExecutionUpdate, InvalidWorkflowExecutionTransition):
            return self._load_failure("WORKFLOW_STATE_CONFLICT")
        except Exception:
            return self._load_failure("WORKFLOW_PERSISTENCE_FAILED")

    @staticmethod
    def _load_failure(code: str) -> dict[str, object]:
        return {
            "route_decision": "FAILED",
            "error_code": code,
            "error_message": "The request could not be loaded or started safely.",
        }

    async def _understand(self, state: AgentState) -> dict[str, object]:
        try:
            understanding = await self._understanding_service.understand(
                state["request_text"],
                workflow_execution_id=state.get("workflow_execution_id"),
            )
        except UnderstandingTimeout:
            return {
                "route_decision": "FAILED",
                "error_code": "UNDERSTANDING_TIMEOUT",
                "error_message": "Issue understanding timed out.",
            }
        except UnderstandingRateLimit:
            return {
                "route_decision": "FAILED",
                "error_code": "UNDERSTANDING_RATE_LIMIT",
                "error_message": "Issue understanding rate limit exceeded.",
            }
        except UnderstandingAuthError:
            return {
                "route_decision": "FAILED",
                "error_code": "UNDERSTANDING_AUTH_ERROR",
                "error_message": "Issue understanding authentication failed.",
            }
        except UnderstandingConnectionError:
            return {
                "route_decision": "FAILED",
                "error_code": "UNDERSTANDING_CONNECTION_ERROR",
                "error_message": "Issue understanding endpoint unavailable.",
            }
        except UnderstandingProviderError:
            return {
                "route_decision": "FAILED",
                "error_code": "UNDERSTANDING_PROVIDER_ERROR",
                "error_message": "Issue understanding provider failed.",
            }
        except UnderstandingEmptyResponse:
            return {
                "route_decision": "FAILED",
                "error_code": "UNDERSTANDING_EMPTY_RESPONSE",
                "error_message": "Issue understanding returned no content.",
            }
        except UnderstandingInvalidOutput:
            return {
                "route_decision": "FAILED",
                "error_code": "UNDERSTANDING_INVALID_OUTPUT",
                "error_message": "Issue understanding did not match the required schema.",
            }
        except UnderstandingUnavailable:
            return {
                "route_decision": "FAILED",
                "error_code": "UNDERSTANDING_UNAVAILABLE",
                "error_message": "Issue understanding provider is unavailable.",
            }
        except Exception:
            return {
                "route_decision": "FAILED",
                "error_code": "UNDERSTANDING_UNAVAILABLE",
                "error_message": "Issue understanding provider is unavailable.",
            }
        return {"understanding": understanding.model_dump(mode="json")}

    @staticmethod
    def _route(state: AgentState) -> dict[str, object]:
        understanding = state["understanding"]
        if state.get("error_code") or understanding is None:
            return {"route_decision": "FAILED"}
        if understanding["permission_change_required"] is True:
            return {"route_decision": "MANUAL_SUPPORT_REQUIRED"}
        if understanding["clarification_required"] is True:
            return {"route_decision": "NEEDS_CLARIFICATION", "clarification_required": True}
        software_value = understanding.get("software_identifier")
        software_id = canonical_software_id(
            software_value if isinstance(software_value, str) else None
        )
        if software_id is None:
            if not software_value:
                return {"route_decision": "NEEDS_CLARIFICATION", "clarification_required": True}
            return {"route_decision": "UNSUPPORTED_SOFTWARE"}
        confidence = understanding.get("confidence")
        if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
            return {
                "route_decision": "FAILED",
                "error_code": "UNDERSTANDING_INVALID_OUTPUT",
                "error_message": "The validated confidence value was unavailable.",
            }
        if confidence < MINIMUM_CONFIDENCE:
            return {"route_decision": "NEEDS_CLARIFICATION", "clarification_required": True}
        return {"route_decision": "QUERY_STATUS", "canonical_software_id": software_id}

    def _query_service_status(self, state: AgentState) -> dict[str, object]:
        workflow_id = state.get("workflow_execution_id")
        software_id = state.get("canonical_software_id")
        if workflow_id is None or software_id is None:
            return self._tool_failure("TOOL_INPUT_INVALID")
        tenant_id = state["tenant_id"]
        actor_id = state.get("requester_id")
        if actor_id is None:
            return self._tool_failure("TOOL_CONTEXT_INVALID")
        context = TenantContext(
            tenant_id, actor_id, state.get("tenant_context_source", "development_config")
        )
        idempotency_key = f"{workflow_id}:service-status:v1"
        try:
            if not self._workflow_still_running(
                context=context,
                execution_id=workflow_id,
                expected_version=state.get("workflow_version"),
            ):
                raise _WorkflowNoLongerRunning
            receipt = self._tool_executor.execute(
                context=context,
                workflow_execution_id=workflow_id,
                query=ServiceStatusQuery(software_identifier=software_id),
                idempotency_key=idempotency_key,
            )
        except IdempotencyConflict:
            return self._tool_failure("TOOL_IDEMPOTENCY_CONFLICT")
        except _WorkflowNoLongerRunning:
            return self._tool_failure("WORKFLOW_STATE_CONFLICT")
        except ServiceStatusExecutionError as error:
            return self._tool_failure(error.code)
        except Exception:
            return self._tool_failure("TOOL_EXECUTION_FAILED")
        if receipt.status is not ToolExecutionStatus.SUCCEEDED or receipt.result is None:
            return self._tool_failure("TOOL_RESULT_UNAVAILABLE")
        return {
            "tool_execution_id": receipt.tool_execution_id,
            "tool_result": receipt.result.model_dump(mode="json"),
        }

    @staticmethod
    def _tool_failure(code: str) -> dict[str, object]:
        return {
            "error_code": code,
            "error_message": "The read-only status query did not complete successfully.",
        }

    @staticmethod
    def _compose_result(state: AgentState) -> dict[str, object]:
        route = state.get("route_decision", "FAILED")
        error_code = state.get("error_code")
        if route == "FAILED" or error_code:
            return {
                "outcome": error_code or "WORKFLOW_FAILED",
                "final_response": "本次诊断未能安全完成，请联系 IT 支持人员；系统未确认服务正常。",
            }
        if route == "NEEDS_CLARIFICATION":
            return {
                "outcome": "NEEDS_CLARIFICATION",
                "final_response": "请补充具体软件名称和完整报错信息，以便继续排查。",
            }
        if route == "MANUAL_SUPPORT_REQUIRED":
            return {
                "outcome": "MANUAL_SUPPORT_REQUIRED",
                "final_response": (
                    "该请求涉及权限变更。本助手不会修改权限，请联系 IT 支持人员处理。"
                ),
            }
        if route == "UNSUPPORTED_SOFTWARE":
            return {
                "outcome": "UNSUPPORTED_SOFTWARE",
                "final_response": (
                    "当前仅支持查询 CRM 和 BUILD_CONSOLE 的本地模拟状态，"
                    "请联系 IT 支持人员处理其他系统。"
                ),
            }
        raw_result = state.get("tool_result")
        try:
            result = ServiceStatusResult.model_validate_json(
                json.dumps(raw_result, ensure_ascii=False), strict=True
            )
        except Exception:
            return {
                "route_decision": "FAILED",
                "outcome": "TOOL_RESULT_INVALID",
                "error_code": "TOOL_RESULT_INVALID",
                "final_response": "状态查询结果无法验证，本次未确认服务状态，请联系 IT 支持人员。",
            }
        if result.availability.value == "AVAILABLE":
            response = (
                f"本地模拟目录显示 {result.software_identifier} 当前可用，未发现模拟服务故障。"
                "这不能证明账号权限正常；请核对账号和报错信息，如仍无法访问请联系 IT 支持人员。"
            )
        elif result.availability.value in {"DEGRADED", "OUTAGE"}:
            detail = result.incident_summary or "模拟目录未提供故障详情。"
            response = (
                f"本地模拟目录显示 {result.software_identifier} 状态为"
                f"{result.service_status.value}。{detail}此结果来自本地 Mock 数据，"
                "已转交 IT 支持人员跟进。"
            )
            return {"outcome": "TICKET_REQUIRED", "final_response": response}
        else:
            response = (
                f"本地模拟目录无法确认 {result.software_identifier} 的状态，已转交 IT 支持人员。"
            )
            return {"outcome": "TICKET_REQUIRED", "final_response": response}
        return {"outcome": "DIAGNOSED", "final_response": response}

    def _finalize_workflow(self, state: AgentState) -> dict[str, object]:
        if not state.get("workflow_started"):
            return {}
        if state.get("defer_workflow_finalization"):
            # The HTTP boundary will atomically persist the ticket/result and CAS transition.
            return {}
        execution_id = state.get("workflow_execution_id")
        version = state.get("workflow_version")
        actor_id = state.get("requester_id")
        if execution_id is None or version is None or actor_id is None:
            return {
                "workflow_status": None,
                "outcome": "WORKFLOW_STATE_CONFLICT",
                "error_code": "WORKFLOW_STATE_CONFLICT",
                "final_response": "工作流状态无法确认，本次结果未标记为成功，请联系 IT 支持人员。",
            }

        outcome = state.get("outcome", "FAILED")
        error_code = state.get("error_code")
        target = self._target_status(outcome)
        try:
            context = TenantContext(
                state["tenant_id"],
                actor_id,
                state.get("tenant_context_source", "development_config"),
            )
            receipt = self._transition(
                context=context,
                execution_id=execution_id,
                expected_version=version,
                target=target,
                error_code=error_code if target is WorkflowExecutionStatus.FAILED else None,
            )
        except (ConcurrentExecutionUpdate, InvalidWorkflowExecutionTransition):
            return {
                "workflow_status": None,
                "outcome": "WORKFLOW_STATE_CONFLICT",
                "error_code": "WORKFLOW_STATE_CONFLICT",
                "final_response": "工作流状态发生并发变化，本次结果未标记为成功，请核对执行记录。",
            }
        except Exception:
            return {
                "workflow_status": None,
                "outcome": "WORKFLOW_PERSISTENCE_FAILED",
                "error_code": "WORKFLOW_PERSISTENCE_FAILED",
                "final_response": "诊断结果无法写入工作流记录，本次未确认成功，请核对执行记录。",
            }
        return {"workflow_status": receipt.state, "workflow_version": receipt.version}

    @staticmethod
    def _target_status(outcome: str) -> WorkflowExecutionStatus:
        if outcome in {
            "NEEDS_CLARIFICATION",
            "MANUAL_SUPPORT_REQUIRED",
            "UNSUPPORTED_SOFTWARE",
            "TICKET_REQUIRED",
        }:
            return WorkflowExecutionStatus.WAITING_USER
        if outcome == "DIAGNOSED":
            return WorkflowExecutionStatus.SUCCEEDED
        return WorkflowExecutionStatus.FAILED

    def _transition(
        self,
        *,
        context: TenantContext,
        execution_id: UUID,
        expected_version: int,
        target: WorkflowExecutionStatus,
        error_code: str | None = None,
    ) -> WorkflowExecutionReceipt:
        with self._session_factory() as session:
            return WorkflowExecutionService(session).transition(
                context=context,
                execution_id=execution_id,
                target=target,
                expected_version=expected_version,
                error_code=error_code,
            )

    def _workflow_still_running(
        self,
        *,
        context: TenantContext,
        execution_id: UUID,
        expected_version: int | None,
    ) -> bool:
        if expected_version is None:
            return False
        with self._session_factory() as session:
            receipt = WorkflowExecutionService(session).get(
                context=context, execution_id=execution_id
            )
        return (
            receipt.state is WorkflowExecutionStatus.RUNNING and receipt.version == expected_version
        )

    @staticmethod
    def _after_load(state: AgentState) -> Literal["understand", "compose_result"]:
        return "understand" if not state.get("error_code") else "compose_result"

    @staticmethod
    def _after_understanding(state: AgentState) -> Literal["route", "compose_result"]:
        return (
            "route"
            if state.get("understanding") is not None and not state.get("error_code")
            else "compose_result"
        )

    @staticmethod
    def _after_route(state: AgentState) -> Literal["query_service_status", "compose_result"]:
        return (
            "query_service_status"
            if state.get("route_decision") == "QUERY_STATUS"
            else "compose_result"
        )
