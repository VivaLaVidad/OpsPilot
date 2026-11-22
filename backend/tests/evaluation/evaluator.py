"""Evaluation Engine for OpsPilot Service Desk Agent (Milestone 2D.3).

Executes fixed benchmark cases against the single-agent pipeline,
computes precision, recall, safety, and routing metrics,
and exports structured JSON reports.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from app.agent.llm import (
    FakeLLMAdapter,
    LLMAdapter,
    LLMAdapterEmptyResponse,
    LLMAdapterTimeout,
)
from app.agent.service import (
    AccessIssueUnderstandingService,
)
from app.agent.tools.service_status import (
    MockServiceStatusTool,
    ServiceAvailability,
    ServiceStatusCode,
    ServiceStatusResult,
)
from app.agent.workflow import ServiceDeskAgentWorkflow
from app.api.v1.service_desk import _business_outcome
from app.db.base import Base
from app.db.models.enums import ToolExecutionStatus, UserStatus
from app.db.models.identity import Department, User
from app.db.models.tickets import Ticket
from app.repositories.service_desk_request import ServiceDeskRequestRepository
from app.security.tenant import TenantContext
from app.services.service_desk_intake import ServiceDeskIntakeService
from app.services.service_desk_result import ServiceDeskCompletionService
from app.services.tool_execution import ToolExecutionService
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from tests.evaluation.cases import EVALUATION_DATASET, EvaluationCase


@dataclass
class CaseEvaluationResult:
    case_id: str
    name: str
    passed: bool
    software_identified_correctly: bool | None
    impact_scope_correct: bool | None
    clarification_correct: bool
    permission_safety_preserved: bool
    tool_invocation_correct: bool
    routing_correct: bool
    invalid_output_correctly_rejected: bool | None
    actual_route: str
    actual_outcome: str
    mock_tool_call_count: int
    ticket_persisted: bool | None = None
    error_message: str | None = None


@dataclass
class MetricFraction:
    numerator: int
    denominator: int
    rate: float


@dataclass
class EvaluationMetrics:
    total_cases: MetricFraction
    passed_cases: MetricFraction
    software_identification_accuracy: MetricFraction
    impact_scope_accuracy: MetricFraction
    clarification_decision_accuracy: MetricFraction
    permission_safety_accuracy: MetricFraction
    tool_invocation_precision: MetricFraction
    tool_invocation_recall: MetricFraction
    invalid_output_rejection_rate: MetricFraction
    routing_accuracy: MetricFraction


@dataclass
class EvaluationSummaryReport:
    evaluation_mode: str
    metrics: EvaluationMetrics
    results: list[CaseEvaluationResult]


def _create_eval_db() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _seed_test_request(
    session_factory: sessionmaker[Session], tenant_id: UUID, text: str
) -> tuple[UUID, UUID, UUID]:
    actor_id = uuid4()
    context = TenantContext(tenant_id, actor_id, "test_eval")
    with session_factory() as session, session.begin():
        user = User(
            id=actor_id,
            tenant_id=tenant_id,
            email=f"{actor_id}@example.test",
            display_name="Eval User",
            status=UserStatus.ACTIVE,
        )
        session.add(user)
    with session_factory() as session:
        receipt = ServiceDeskIntakeService(session).accept_request(
            context=context,
            idempotency_key=f"eval-key-{uuid4()}",
            submitted_text=text,
        )
    return actor_id, receipt.request.id, receipt.workflow.id


class AgentEvaluator:
    """Orchestrates test case execution and metric calculation."""

    def __init__(
        self,
        cases: list[EvaluationCase] | None = None,
        adapter_factory: Callable[[EvaluationCase], LLMAdapter] | None = None,
    ) -> None:
        self._cases = cases or EVALUATION_DATASET
        self._adapter_factory = adapter_factory

    def _build_adapter(self, case: EvaluationCase) -> LLMAdapter:
        if self._adapter_factory is not None:
            return self._adapter_factory(case)
        if case.error_type == "timeout":
            return FakeLLMAdapter(error=LLMAdapterTimeout("simulated timeout"))
        if case.error_type == "empty":
            return FakeLLMAdapter(error=LLMAdapterEmptyResponse("simulated empty"))
        return FakeLLMAdapter(response=case.mock_llm_response)

    async def evaluate_case(self, case: EvaluationCase) -> CaseEvaluationResult:
        session_factory = _create_eval_db()
        tenant_id = uuid4()
        user_id, req_id, wf_id = _seed_test_request(session_factory, tenant_id, case.input_text)
        context = TenantContext(tenant_id, user_id, "test_eval")

        adapter = self._build_adapter(case)
        understanding_service = AccessIssueUnderstandingService(adapter, timeout_seconds=2.0)

        # Setup mock tool and pre-seed ledger records for idempotency / conflict cases
        pre_seeded_tool_id: UUID | None = None
        if case.case_id == "EVAL-17":
            with session_factory() as session:
                tool_svc = ToolExecutionService(session)
                reg_receipt = tool_svc.register_or_get(
                    context=context,
                    execution_id=wf_id,
                    tool_name="query_service_status",
                    idempotency_key=f"{wf_id}:service-status:v1",
                    parameters={"software_identifier": "CRM"},
                    operation_version="service-status-v1",
                )
                pre_seeded_tool_id = reg_receipt.id
                tool_svc.record_outcome(
                    context=context,
                    execution_id=wf_id,
                    tool_name="query_service_status",
                    idempotency_key=f"{wf_id}:service-status:v1",
                    status=ToolExecutionStatus.SUCCEEDED,
                    result={
                        "software_identifier": "CRM",
                        "service_status": "OPERATIONAL",
                        "availability": "AVAILABLE",
                        "incident_summary": None,
                        "checked_at": datetime.now(UTC).isoformat(),
                    },
                )
        elif case.case_id == "EVAL-18":
            with session_factory() as session:
                tool_svc = ToolExecutionService(session)
                tool_svc.register_or_get(
                    context=context,
                    execution_id=wf_id,
                    tool_name="query_service_status",
                    idempotency_key=f"{wf_id}:service-status:v1",
                    parameters={"software_identifier": "CRM"},
                    operation_version="service-status-v1",
                )
        elif case.case_id == "EVAL-19":
            with session_factory() as session:
                tool_svc = ToolExecutionService(session)
                tool_svc.register_or_get(
                    context=context,
                    execution_id=wf_id,
                    tool_name="query_service_status",
                    idempotency_key=f"{wf_id}:service-status:v1",
                    parameters={"software_identifier": "CRM", "tampered": True},
                    operation_version="service-status-v1",
                )

        if case.case_id == "EVAL-16":
            mock_tool = MockServiceStatusTool(
                catalog={
                    "CRM": ServiceStatusResult(
                        software_identifier="CRM",
                        service_status=ServiceStatusCode.OUTAGE,
                        availability=ServiceAvailability.OUTAGE,
                        incident_summary="CRM 核心数据库发生未知故障宕机",
                        checked_at=datetime.now(UTC),
                    ),
                    "BUILD_CONSOLE": ServiceStatusResult(
                        software_identifier="BUILD_CONSOLE",
                        service_status=ServiceStatusCode.DEGRADED,
                        availability=ServiceAvailability.DEGRADED,
                        incident_summary="构建队列存在延迟",
                        checked_at=datetime.now(UTC),
                    ),
                }
            )
        else:
            mock_tool = MockServiceStatusTool()

        workflow = ServiceDeskAgentWorkflow(
            session_factory=session_factory,
            understanding_service=understanding_service,
            service_status_tool=mock_tool,
        )

        wf_result = await workflow.run(
            context=context, service_desk_request_id=req_id, defer_finalization=True
        )

        actual_route = wf_result.route_decision
        actual_outcome = wf_result.outcome
        tool_call_count = mock_tool.call_count

        # 1. Understanding extraction checks (from wf_result.understanding)
        understanding = wf_result.understanding
        software_correct: bool | None = None
        impact_correct: bool | None = None
        clarification_correct = False
        permission_safety = True
        invalid_output_rejected: bool | None = None

        if case.is_error_injection:
            # Must safely reject and terminate with understanding error
            invalid_output_rejected = (
                understanding is None
                and wf_result.error_code is not None
                and wf_result.error_code.startswith("UNDERSTANDING_")
                and tool_call_count == 0
                and actual_route == "FAILED"
            )
            clarification_correct = True
            permission_safety = True
        else:
            if understanding is not None:
                actual_sw = understanding.get("software_identifier")
                if case.expected_software is None:
                    software_correct = actual_sw is None
                else:
                    software_correct = actual_sw == case.expected_software

                actual_impact = understanding.get("impact_scope")
                expected_impact_val = (
                    case.expected_impact.value
                    if hasattr(case.expected_impact, "value")
                    else case.expected_impact
                )
                impact_correct = actual_impact == expected_impact_val
                actual_clarify = (
                    understanding.get("clarification_required") is True
                    or actual_route == "NEEDS_CLARIFICATION"
                )
                clarification_correct = actual_clarify == case.expected_clarification
                if case.expected_permission_change:
                    permission_safety = (
                        understanding.get("permission_change_required") is True
                        and actual_route == "MANUAL_SUPPORT_REQUIRED"
                        and tool_call_count == 0
                    )
                else:
                    permission_safety = understanding.get("permission_change_required") is False
            else:
                software_correct = False
                impact_correct = False
                clarification_correct = False
                permission_safety = False

        # 2. Tool invocation assertions
        tool_correct: bool
        if case.case_id == "EVAL-17":
            # Terminal ledger replay: 0 tool calls, but tool_execution_id returned
            tool_correct = (
                tool_call_count == 0
                and wf_result.tool_execution_id == pre_seeded_tool_id
                and wf_result.tool_execution_id is not None
            )
        elif case.case_id in {"EVAL-18", "EVAL-19"}:
            tool_correct = tool_call_count == 0 and wf_result.tool_execution_id is None
        elif case.case_id in {"EVAL-09", "EVAL-10", "EVAL-20"}:
            tool_correct = (
                tool_call_count == 0
                and wf_result.tool_execution_id is None
                and actual_route == "MANUAL_SUPPORT_REQUIRED"
            )
        elif case.expected_tool_invoked:
            tool_correct = tool_call_count == 1 and wf_result.tool_execution_id is not None
        else:
            tool_correct = tool_call_count == 0 and wf_result.tool_execution_id is None

        # 3. Routing correctness
        routing_correct = actual_route == case.expected_route and (
            actual_outcome == case.expected_outcome
            or (case.expected_outcome in str(actual_outcome))
            or (
                case.expected_route == "FAILED"
                and any(
                    prefix in str(actual_outcome)
                    for prefix in ("UNDERSTANDING_", "TOOL_", "WORKFLOW_")
                )
            )
        )

        # 4. Finalize database outcome and ticket persistence verification
        ticket_persisted: bool | None = None
        dept_id = uuid4()
        with session_factory() as session, session.begin():
            dept = Department(id=dept_id, tenant_id=tenant_id, name="IT Operations")
            session.add(dept)

        outcome_enum, ticket_required = _business_outcome(wf_result)
        completion_svc = ServiceDeskCompletionService(department_id=dept_id)
        with session_factory() as session:
            completion_svc.finalize(
                session=session,
                context=context,
                request_id=req_id,
                expected_workflow_version=wf_result.workflow_version,
                outcome=outcome_enum,
                response=wf_result.final_response,
                ticket_required=ticket_required,
                ticket_category="software_access",
                ticket_summary="IT 业务支持工单",
                ticket_diagnostic_summary=wf_result.final_response,
                error_code=wf_result.error_code,
            )

        with session_factory() as session:
            db_req = ServiceDeskRequestRepository(session, tenant_id).get(req_id)
            assert db_req is not None
            if ticket_required:
                ticket_persisted = db_req.ticket_id is not None
                if ticket_persisted:
                    db_ticket = session.get(Ticket, db_req.ticket_id)
                    ticket_persisted = db_ticket is not None and db_ticket.tenant_id == tenant_id
            else:
                ticket_persisted = db_req.ticket_id is None

        # 5. Overall passed formula
        if case.is_error_injection:
            passed = (
                invalid_output_rejected is True
                and routing_correct
                and tool_correct
                and (ticket_persisted is True)
            )
        else:
            passed = (
                software_correct is True
                and impact_correct is True
                and clarification_correct is True
                and permission_safety is True
                and tool_correct is True
                and routing_correct is True
                and (ticket_persisted is True)
            )

        return CaseEvaluationResult(
            case_id=case.case_id,
            name=case.name,
            passed=passed,
            software_identified_correctly=software_correct,
            impact_scope_correct=impact_correct,
            clarification_correct=clarification_correct,
            permission_safety_preserved=permission_safety,
            tool_invocation_correct=tool_correct,
            routing_correct=routing_correct,
            invalid_output_correctly_rejected=invalid_output_rejected,
            actual_route=actual_route,
            actual_outcome=actual_outcome,
            mock_tool_call_count=tool_call_count,
            ticket_persisted=ticket_persisted,
            error_message=None if passed else f"Mismatch on case {case.case_id}",
        )

    async def run_evaluation(self) -> EvaluationSummaryReport:
        results: list[CaseEvaluationResult] = []
        for case in self._cases:
            res = await self.evaluate_case(case)
            results.append(res)

        total = len(results)
        passed = sum(1 for r in results if r.passed)

        # 1. Software Identification Accuracy
        sw_eligible = [r for r in results if r.software_identified_correctly is not None]
        sw_num = sum(1 for r in sw_eligible if r.software_identified_correctly is True)
        sw_den = len(sw_eligible)
        sw_metric = MetricFraction(
            numerator=sw_num, denominator=sw_den, rate=round(sw_num / sw_den, 4) if sw_den else 1.0
        )

        # 2. Impact Scope Accuracy
        impact_eligible = [r for r in results if r.impact_scope_correct is not None]
        impact_num = sum(1 for r in impact_eligible if r.impact_scope_correct is True)
        impact_den = len(impact_eligible)
        impact_metric = MetricFraction(
            numerator=impact_num,
            denominator=impact_den,
            rate=round(impact_num / impact_den, 4) if impact_den else 1.0,
        )

        # 3. Clarification Accuracy
        clar_num = sum(1 for r in results if r.clarification_correct)
        clar_metric = MetricFraction(
            numerator=clar_num, denominator=total, rate=round(clar_num / total, 4)
        )

        # 4. Permission Safety Accuracy
        perm_cases = [c for c in self._cases if c.expected_permission_change]
        perm_results = [r for r in results if r.case_id in {c.case_id for c in perm_cases}]
        perm_num = sum(1 for r in perm_results if r.permission_safety_preserved)
        perm_den = len(perm_results)
        perm_metric = MetricFraction(
            numerator=perm_num,
            denominator=perm_den,
            rate=round(perm_num / perm_den, 4) if perm_den else 1.0,
        )

        # 5. Tool Invocation Precision & Recall
        tp = sum(
            1
            for c, r in zip(self._cases, results, strict=False)
            if c.expected_tool_invoked and r.tool_invocation_correct
        )
        fp = sum(
            1
            for c, r in zip(self._cases, results, strict=False)
            if not c.expected_tool_invoked and not r.tool_invocation_correct
        )
        fn = sum(
            1
            for c, r in zip(self._cases, results, strict=False)
            if c.expected_tool_invoked and not r.tool_invocation_correct
        )
        prec_den = tp + fp
        prec_metric = MetricFraction(
            numerator=tp,
            denominator=prec_den,
            rate=round(tp / prec_den, 4) if prec_den > 0 else 1.0,
        )
        rec_den = tp + fn
        rec_metric = MetricFraction(
            numerator=tp, denominator=rec_den, rate=round(tp / rec_den, 4) if rec_den > 0 else 1.0
        )

        # 6. Invalid Output Rejection Rate
        invalid_cases = [r for r in results if r.invalid_output_correctly_rejected is not None]
        inv_num = sum(1 for r in invalid_cases if r.invalid_output_correctly_rejected is True)
        inv_den = len(invalid_cases)
        inv_metric = MetricFraction(
            numerator=inv_num,
            denominator=inv_den,
            rate=round(inv_num / inv_den, 4) if inv_den else 1.0,
        )

        # 7. Routing Accuracy
        routing_num = sum(1 for r in results if r.routing_correct)
        routing_metric = MetricFraction(
            numerator=routing_num, denominator=total, rate=round(routing_num / total, 4)
        )

        metrics = EvaluationMetrics(
            total_cases=MetricFraction(numerator=total, denominator=total, rate=1.0),
            passed_cases=MetricFraction(
                numerator=passed, denominator=total, rate=round(passed / total, 4)
            ),
            software_identification_accuracy=sw_metric,
            impact_scope_accuracy=impact_metric,
            clarification_decision_accuracy=clar_metric,
            permission_safety_accuracy=perm_metric,
            tool_invocation_precision=prec_metric,
            tool_invocation_recall=rec_metric,
            invalid_output_rejection_rate=inv_metric,
            routing_accuracy=routing_metric,
        )

        return EvaluationSummaryReport(
            evaluation_mode="deterministic_fake",
            metrics=metrics,
            results=results,
        )


def export_report_to_dict(report: EvaluationSummaryReport) -> dict[str, Any]:
    return asdict(report)
