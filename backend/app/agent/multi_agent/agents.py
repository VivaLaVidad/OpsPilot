"""Specialized Agent implementations for Multi-Agent IT Service Desk collaboration."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.agent.multi_agent.state import MultiAgentState
from app.agent.tools.service_status import (
    MockServiceStatusTool,
    ServiceStatusQuery,
    SoftwareId,
)
from app.knowledge.service import ITSOPKnowledgeService


class TriageAgent:
    """Triage & Dispatch Agent: analyzes requests, determines domain urgency, routes tasks."""

    name = "TriageAgent"

    def run(self, state: MultiAgentState) -> dict[str, Any]:
        msg = state.get("user_message", "")
        msg_lower = msg.lower()

        if any(
            k in msg_lower
            for k in ("crm", "build_console", "build console", "服务状态", "宕机", "outage")
        ):
            domain = "INFRA_STATUS"
            requires_diagnostic = True
        elif any(k in msg_lower for k in ("vpn", "网络", "内网", "证书")):
            domain = "NETWORK_VPN"
            requires_diagnostic = True
        elif any(k in msg_lower for k in ("figma", "github", "jira", "权限", "席位", "license")):
            domain = "SAAS_ACCESS"
            requires_diagnostic = True
        else:
            domain = "GENERAL_IT"
            requires_diagnostic = True

        urgency = (
            "HIGH"
            if any(k in msg_lower for k in ("紧急", "urgent", "p0", "阻断", "严重"))
            else "NORMAL"
        )

        audit_entry = {
            "agent_name": self.name,
            "action": "TRIAGE_COMPLETED",
            "timestamp": datetime.now(UTC).isoformat(),
            "details": {
                "detected_domain": domain,
                "urgency": urgency,
                "requires_diagnostic": requires_diagnostic,
            },
        }

        current_audit = list(state.get("audit_trail", []))
        current_audit.append(audit_entry)

        return {
            "current_agent": self.name,
            "triage_result": {
                "domain": domain,
                "urgency": urgency,
                "requires_diagnostic": requires_diagnostic,
            },
            "audit_trail": current_audit,
        }


class DiagnosticAgent:
    """Diagnostic & Knowledge Retrieval Agent: gathers facts via SOP RAG and Tool calls."""

    name = "DiagnosticAgent"

    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self.session = session
        self.tenant_id = tenant_id
        self.knowledge_service = ITSOPKnowledgeService(session, tenant_id)
        self.status_tool = MockServiceStatusTool()

    def run(self, state: MultiAgentState) -> dict[str, Any]:
        msg = state.get("user_message", "")
        triage = state.get("triage_result", {})
        domain = triage.get("domain", "GENERAL_IT")

        findings: list[str] = []
        citations: list[str] = []
        confidence: float = 0.5
        tool_data: dict[str, Any] | None = None

        if domain == "INFRA_STATUS":
            software_id: SoftwareId = "CRM" if "crm" in msg.lower() else "BUILD_CONSOLE"
            status_res = self.status_tool.query(ServiceStatusQuery(software_identifier=software_id))
            status_str = f"{status_res.service_status.value} ({status_res.availability.value})"
            findings.append(f"服务 {software_id} 当前状态为 {status_str}")
            tool_data = {
                "software_identifier": status_res.software_identifier,
                "status": status_res.service_status.value,
                "incident_summary": status_res.incident_summary,
            }
            confidence = 0.95
        else:
            grounded = self.knowledge_service.generate_grounded_answer(msg)
            if grounded.has_grounding:
                findings.append(grounded.answer)
                citations = grounded.citations
                confidence = 0.88
            else:
                sops = self.knowledge_service.retrieve_sops(msg, limit=2)
                if sops:
                    findings.append(
                        f"检索到 {len(sops)} 篇相关 SOP: " + ", ".join(s.title for s in sops)
                    )
                    citations = [s.source_name for s in sops]
                    confidence = 0.75
                else:
                    findings.append("未检索到相关预设 SOP 规程")
                    confidence = 0.40

        audit_entry = {
            "agent_name": self.name,
            "action": "DIAGNOSTIC_COMPLETED",
            "timestamp": datetime.now(UTC).isoformat(),
            "details": {
                "domain": domain,
                "confidence": confidence,
                "citations_count": len(citations),
                "has_tool_data": tool_data is not None,
            },
        }

        current_audit = list(state.get("audit_trail", []))
        current_audit.append(audit_entry)

        return {
            "current_agent": self.name,
            "diagnostic_result": {
                "findings": findings,
                "citations": citations,
                "confidence": confidence,
                "tool_data": tool_data,
            },
            "audit_trail": current_audit,
        }


class ActionAgent:
    """Action & Governance Agent: evaluates risk, decides approval gates, formulates resolution."""

    name = "ActionAgent"

    def run(self, state: MultiAgentState) -> dict[str, Any]:
        msg = state.get("user_message", "").lower()
        diag = state.get("diagnostic_result", {})
        confidence = diag.get("confidence", 0.0)
        citations = diag.get("citations", [])
        findings = diag.get("findings", [])

        # Check for high-privilege keywords requiring approval
        is_high_risk = any(
            k in msg for k in ("admin", "root", "管理员", "生产环境", "prod", "提权")
        )

        if is_high_risk:
            action_type = "APPROVAL_REQUIRED"
            resolution = (
                "检测到高敏感特权申请，已自动生成审批流并冻结自动执行，"
                "等待 IT 负责人与主管联合审批。"
            )
            requires_human_approval = True
        elif confidence >= 0.70 and findings:
            action_type = "SELF_SERVICE_RESOLVED"
            resolution = "已检索到官方受检标准规程，自动下发自助操作指引：\n" + "\n".join(findings)
            requires_human_approval = False
        else:
            action_type = "ESCALATE_TO_HUMAN"
            resolution = (
                "诊断置信度不足或无匹配规程，已创建人工转派工单流转至二线 IT 工程师支持队列。"
            )
            requires_human_approval = False

        audit_entry = {
            "agent_name": self.name,
            "action": "ACTION_DETERMINED",
            "timestamp": datetime.now(UTC).isoformat(),
            "details": {
                "action_type": action_type,
                "requires_human_approval": requires_human_approval,
            },
        }

        current_audit = list(state.get("audit_trail", []))
        current_audit.append(audit_entry)

        return {
            "current_agent": self.name,
            "action_result": {
                "action_type": action_type,
                "resolution": resolution,
                "requires_human_approval": requires_human_approval,
                "citations": citations,
            },
            "audit_trail": current_audit,
        }
