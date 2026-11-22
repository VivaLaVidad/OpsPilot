"""HTTP endpoints for employee service-desk intake, query, trace, and reconciliation."""

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.agent.workflow import AgentWorkflowResult, ServiceDeskAgentWorkflow
from app.api.dependencies.service_desk import get_service_desk_agent
from app.api.dependencies.tenant import get_tenant_context
from app.api.schemas.service_desk import (
    ExecutionTraceResponse,
    RuntimeInfoResponse,
    ServiceDeskReconcileRequestBody,
    ServiceDeskRequestBody,
    ServiceDeskRequestListItem,
    ServiceDeskRequestResponse,
)
from app.core.logging_context import get_request_id
from app.core.logging_setup import get_logger
from app.db.models.enums import (
    ServiceDeskOutcome,
    ToolExecutionStatus,
    WorkflowExecutionStatus,
)
from app.db.models.service_desk import ServiceDeskRequest
from app.db.models.workflow import ToolExecution, WorkflowExecution
from app.db.session import get_db_session
from app.domain.workflow_lifecycle import WorkflowExecutionNotFound
from app.repositories.audit_log import AuditLogRepository
from app.repositories.service_desk_request import ServiceDeskRequestRepository
from app.security.tenant import TenantContext
from app.services.service_desk_intake import ServiceDeskIntakeService
from app.services.service_desk_reconciliation import ServiceDeskReconciliationService
from app.services.service_desk_result import (
    ServiceDeskCompletionService,
    ServiceDeskQueryService,
    ServiceDeskResultReceipt,
)
from app.services.service_desk_trace import ServiceDeskTraceService

logger = get_logger("opspilot.service_desk")

router = APIRouter(tags=["service-desk"])
requests_router = APIRouter(prefix="/service-desk/requests")


def _business_outcome(result: AgentWorkflowResult) -> tuple[ServiceDeskOutcome, bool]:
    outcome = result.outcome
    if outcome in {"DIAGNOSED", ServiceDeskOutcome.ANSWERED.value}:
        return ServiceDeskOutcome.ANSWERED, False
    if outcome in {
        "TICKET_REQUIRED",
        "MANUAL_SUPPORT_REQUIRED",
        "UNSUPPORTED_SOFTWARE",
        ServiceDeskOutcome.TICKET_CREATED.value,
    }:
        return ServiceDeskOutcome.TICKET_CREATED, True
    if outcome in {
        "NEEDS_CLARIFICATION",
        ServiceDeskOutcome.NEEDS_CLARIFICATION.value,
    }:
        return ServiceDeskOutcome.NEEDS_CLARIFICATION, False
    return ServiceDeskOutcome.FAILED, False


def _to_response(receipt: ServiceDeskResultReceipt) -> ServiceDeskRequestResponse:
    return ServiceDeskRequestResponse(
        request_id=receipt.request_id,
        workflow_execution_id=receipt.workflow_execution_id,
        outcome=receipt.outcome,
        response=receipt.response,
        ticket_id=receipt.ticket_id,
        workflow_status=receipt.workflow_status,
        completed_at=receipt.completed_at,
    )


def _http_result(receipt: ServiceDeskResultReceipt) -> ServiceDeskRequestResponse | JSONResponse:
    body = _to_response(receipt)
    if receipt.outcome in {
        ServiceDeskOutcome.PROCESSING,
        ServiceDeskOutcome.NEEDS_RECONCILIATION,
    }:
        return JSONResponse(status_code=202, content=body.model_dump(mode="json"))
    return body


@requests_router.post(
    "", response_model=ServiceDeskRequestResponse, summary="Submit an IT support request"
)
async def submit_request(
    payload: ServiceDeskRequestBody,
    request: Request,
    agent: Annotated[ServiceDeskAgentWorkflow, Depends(get_service_desk_agent)],
    context: Annotated[TenantContext, Depends(get_tenant_context)],
    session: Annotated[Session, Depends(get_db_session)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ServiceDeskRequestResponse | JSONResponse:
    request_id_str = getattr(request.state, "request_id", None)
    logger.bind(request_id=request_id_str).info("service_desk.request.received")
    intake = ServiceDeskIntakeService(session).accept_request(
        context=context,
        idempotency_key=idempotency_key or f"req-{uuid4()}",
        submitted_text=payload.message,
    )
    if not intake.workflow.created:
        stored = ServiceDeskQueryService().get(
            session=session,
            context=context,
            request_id=intake.request.id,
        )
        return _http_result(stored)

    try:
        workflow_result = await agent.run(
            context,
            intake.request.id,
            defer_finalization=True,
        )
    except Exception as exc:
        logger.bind(request_id=request_id_str).error(
            "service_desk.workflow.execution_failed",
            error=str(exc),
        )
        stored = ServiceDeskQueryService().get(
            session=session,
            context=context,
            request_id=intake.request.id,
        )
        return _http_result(stored)
    outcome_enum, ticket_required = _business_outcome(workflow_result)
    department_id = request.app.state.settings.it_support_department_id
    completion_svc = ServiceDeskCompletionService(department_id=department_id)
    expected_version = (
        workflow_result.workflow_version
        if workflow_result.workflow_version is not None
        else intake.workflow.version
    )
    completed_receipt = completion_svc.finalize(
        session=session,
        context=context,
        request_id=intake.request.id,
        expected_workflow_version=expected_version,
        outcome=outcome_enum,
        response=workflow_result.final_response,
        ticket_required=ticket_required,
        ticket_category="software_access",
        ticket_summary="IT 业务支持工单",
        ticket_diagnostic_summary=workflow_result.final_response,
        error_code=workflow_result.error_code,
    )
    return _http_result(completed_receipt)


@requests_router.get(
    "",
    response_model=list[ServiceDeskRequestListItem],
    summary="List recent requests for the current tenant",
)
def list_recent_requests(
    session: Annotated[Session, Depends(get_db_session)],
    context: Annotated[TenantContext, Depends(get_tenant_context)],
    limit: int = 20,
) -> list[ServiceDeskRequestListItem]:
    repo = ServiceDeskRequestRepository(session, context.tenant_id)
    rows = repo.list_recent(limit=limit)
    return [
        ServiceDeskRequestListItem(
            id=row.id,
            workflow_execution_id=row.workflow_execution_id,
            requester_id=row.requester_id,
            outcome=ServiceDeskOutcome(row.outcome) if row.outcome else None,
            result_text=row.result_text,
            ticket_id=row.ticket_id,
            submitted_text_preview=row.submitted_text[:120],
            created_at=row.created_at,
            completed_at=row.completed_at,
        )
        for row in rows
    ]


@requests_router.get(
    "/{request_id}", response_model=ServiceDeskRequestResponse, summary="Get request status"
)
def get_request(
    request_id: UUID,
    session: Annotated[Session, Depends(get_db_session)],
    context: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ServiceDeskRequestResponse | JSONResponse:
    receipt = ServiceDeskQueryService().get(session=session, context=context, request_id=request_id)
    return _http_result(receipt)


@requests_router.post(
    "/{request_id}/reconcile",
    response_model=ServiceDeskRequestResponse,
    summary="Controlled human-in-the-loop reconciliation for stalled or interrupted requests",
)
def reconcile_request(
    request_id: UUID,
    payload: ServiceDeskReconcileRequestBody,
    request: Request,
    context: Annotated[TenantContext, Depends(get_tenant_context)],
    session: Annotated[Session, Depends(get_db_session)],
) -> ServiceDeskRequestResponse | JSONResponse:
    department_id = request.app.state.settings.it_support_department_id
    correlation_id = getattr(request.state, "request_id", None) or get_request_id()
    receipt = ServiceDeskReconciliationService(department_id=department_id).reconcile(
        session=session,
        context=context,
        request_id=request_id,
        resolution=payload.resolution,
        tool_result=payload.tool_result,
        error_code=payload.error_code,
        comment=payload.comment,
        create_ticket=payload.create_ticket,
        correlation_id=correlation_id,
    )
    request_id_str = getattr(request.state, "request_id", None)
    logger.bind(
        request_id=request_id_str,
        workflow_execution_id=str(receipt.workflow_execution_id),
    ).info(
        "service_desk.request.reconciled",
        outcome=receipt.outcome.value,
        resolution=payload.resolution,
    )
    return _http_result(receipt)


@requests_router.get(
    "/{request_id}/trace",
    response_model=ExecutionTraceResponse,
    summary="Get execution trace for a service-desk request",
)
def get_request_trace(
    request_id: UUID,
    session: Annotated[Session, Depends(get_db_session)],
    context: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ExecutionTraceResponse:
    return ServiceDeskTraceService().get_trace(
        session=session,
        context=context,
        request_id=request_id,
    )


@router.get(
    "/service-desk/runtime-info",
    response_model=RuntimeInfoResponse,
    summary="Get sanitized runtime metadata for the demo console",
)
def get_runtime_info(
    request: Request,
    session: Annotated[Session, Depends(get_db_session)],
) -> RuntimeInfoResponse:
    settings = request.app.state.settings
    dialect_name = session.bind.dialect.name if session.bind else "unknown"
    return RuntimeInfoResponse(
        app_env=settings.app_env,
        llm_provider=settings.llm_provider,
        llm_model=settings.llm_model,
        llm_response_mode=settings.llm_response_mode,
        database_dialect=dialect_name,
        allowlisted_tools=["CRM", "BUILD_CONSOLE"],
    )


@router.post(
    "/service-desk/demo/simulate-stalled",
    response_model=ServiceDeskRequestResponse,
    summary="Simulate a stalled STARTED execution for demo reconciliation",
)
def simulate_stalled_request(
    request: Request,
) -> ServiceDeskRequestResponse | JSONResponse:
    settings = request.app.state.settings
    if settings.app_env == "production":
        raise HTTPException(
            status_code=403,
            detail="Demo simulation endpoints are strictly forbidden in production",
        )
    context = get_tenant_context(request)
    if context.actor_id is None:
        raise WorkflowExecutionNotFound

    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        raise HTTPException(status_code=503, detail="Database session unavailable")

    with session_factory() as session:
        with session.begin():
            now = datetime.now(UTC)
            past = now - timedelta(seconds=400)
            submitted_text = "[模拟卡死] 访问 CRM 异常中断，工具已发起但未收到外部响应"
            sim_hash = hashlib.sha256(f"{submitted_text}-{uuid4()}".encode()).hexdigest()
            wf = WorkflowExecution(
                id=uuid4(),
                tenant_id=context.tenant_id,
                requester_id=context.actor_id,
                graph_thread_id=f"demo-thread-{uuid4().hex[:8]}",
                state=WorkflowExecutionStatus.RUNNING,
                current_node="query_service_status",
                version=2,
                attempt=1,
                error_code="EXECUTION_STALE_NEEDS_RECONCILIATION",
                idempotency_key=f"demo-sim-wf-{uuid4().hex[:16]}",
                request_hash=sim_hash,
                created_at=past,
                updated_at=now,
            )
            session.add(wf)
            session.flush()

            tool = ToolExecution(
                id=uuid4(),
                tenant_id=context.tenant_id,
                execution_id=wf.id,
                tool_name="query_service_status",
                idempotency_key=f"{wf.id}:service-status:v1",
                request_hash=sim_hash,
                status=ToolExecutionStatus.STARTED,
                result=None,
                error_code=None,
                started_at=past,
                finished_at=None,
            )
            session.add(tool)

            req = ServiceDeskRequest(
                id=uuid4(),
                tenant_id=context.tenant_id,
                requester_id=context.actor_id,
                workflow_execution_id=wf.id,
                submitted_text=submitted_text,
                request_hash=sim_hash,
                outcome="NEEDS_RECONCILIATION",
                result_text="执行已超时或中断，系统不会自动重跑；请由 IT 支持人员对账。",
                completed_at=None,
                created_at=past,
                updated_at=now,
            )
            session.add(req)
            session.flush()

            audit_repo = AuditLogRepository(session, context.tenant_id)
            corr_id = (
                getattr(request.state, "request_id", None) or get_request_id() or f"sim-{req.id}"
            )
            audit_repo.create(
                actor_id=context.actor_id,
                actor_snapshot=f"demo:simulator:{context.actor_id}",
                action="workflow.stale_escalated",
                resource_type="service_desk_request",
                resource_id=req.id,
                request_id=corr_id,
                before_summary={"outcome": "PROCESSING", "workflow_version": 1},
                after_summary={
                    "outcome": "NEEDS_RECONCILIATION",
                    "error_code": "EXECUTION_STALE_NEEDS_RECONCILIATION",
                },
            )

    receipt = ServiceDeskResultReceipt(
        request_id=req.id,
        workflow_execution_id=wf.id,
        outcome=ServiceDeskOutcome.NEEDS_RECONCILIATION,
        response=req.result_text or "",
        ticket_id=None,
        workflow_status=WorkflowExecutionStatus.RUNNING,
        completed_at=None,
        persisted=True,
    )
    return _http_result(receipt)


router.include_router(requests_router)
