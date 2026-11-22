"""Service layer for IT-SOP Grounded RAG retrieval and synthesis."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from app.knowledge.repository import KnowledgeRepository
from app.knowledge.schemas import GroundedAnswerResult, SOPRetrievalResult
from app.security.tenant import TenantContext


class ITSOPKnowledgeService:
    """Orchestrates tenant-isolated IT-SOP retrieval and grounded answer synthesis."""

    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self._session = session
        self._tenant_id = tenant_id
        self._repo = KnowledgeRepository(session, tenant_id)

    @classmethod
    def from_context(cls, session: Session, context: TenantContext) -> ITSOPKnowledgeService:
        return cls(session, context.tenant_id)

    def retrieve_sops(
        self,
        query: str,
        *,
        limit: int = 3,
        min_score: float = 0.15,
    ) -> list[SOPRetrievalResult]:
        """Retrieve relevant IT-SOP chunks with provenance and relevance scores."""
        return self._repo.search_chunks(query, limit=limit, min_score=min_score)

    def generate_grounded_answer(
        self,
        query: str,
        *,
        min_score: float = 0.2,
    ) -> GroundedAnswerResult:
        """Synthesize a grounded answer using matched IT-SOP chunks with explicit citations."""
        matched = self.retrieve_sops(query, limit=2, min_score=min_score)
        if not matched:
            return GroundedAnswerResult(
                answer="未在企业 IT-SOP 知识库中找到相关排障指引，建议转交 IT 统一服务台人工处理。",
                has_grounding=False,
                citations=[],
                matched_chunks=[],
            )

        citations = [f"{m.title} ({m.source_name})" for m in matched]
        # Build concise grounded response citing the source
        primary = matched[0]
        answer = (
            f"根据《{primary.title}》（来源：{primary.source_name}）：\n"
            f"{primary.content}\n\n"
            f"如按照上述规范操作后问题仍未解决，系统将协助为您创建技术支持工单。"
        )

        return GroundedAnswerResult(
            answer=answer,
            has_grounding=True,
            citations=citations,
            matched_chunks=matched,
        )

    def seed_sops_if_empty(self, department_id: UUID) -> None:
        """Ensure tenant has standard enterprise IT SOP knowledge documents."""
        self._repo.seed_default_sops(department_id)
