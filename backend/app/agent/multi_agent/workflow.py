"""LangGraph-based Multi-Agent collaboration workflow for IT Service Desk operations."""

from __future__ import annotations

from typing import Literal, cast
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from app.agent.multi_agent.agents import ActionAgent, DiagnosticAgent, TriageAgent
from app.agent.multi_agent.state import MultiAgentState


def _route_after_triage(state: MultiAgentState) -> Literal["diagnostic", "action"]:
    triage = state.get("triage_result", {})
    if triage.get("requires_diagnostic", False):
        return "diagnostic"
    return "action"


class MultiAgentWorkflow:
    """Orchestrates Triage, Diagnostic, and Action agents via a compiled LangGraph StateGraph."""

    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self.session = session
        self.tenant_id = tenant_id
        self.triage_agent = TriageAgent()
        self.diagnostic_agent = DiagnosticAgent(session, tenant_id)
        self.action_agent = ActionAgent()
        self.graph = self._build_graph().compile()

    def _build_graph(self) -> StateGraph:
        builder = StateGraph(MultiAgentState)

        builder.add_node("triage", self.triage_agent.run)
        builder.add_node("diagnostic", self.diagnostic_agent.run)
        builder.add_node("action", self.action_agent.run)

        builder.add_edge(START, "triage")
        builder.add_conditional_edges(
            "triage",
            _route_after_triage,
            {"diagnostic": "diagnostic", "action": "action"},
        )
        builder.add_edge("diagnostic", "action")
        builder.add_edge("action", END)

        return builder

    def run(
        self,
        user_message: str,
        request_id: UUID,
    ) -> MultiAgentState:
        initial_state: MultiAgentState = {
            "request_id": request_id,
            "tenant_id": self.tenant_id,
            "user_message": user_message,
            "current_agent": "START",
            "audit_trail": [],
        }
        final_state = self.graph.invoke(initial_state)
        return cast(MultiAgentState, final_state)
