"""HTTP endpoints for IT-SOP Knowledge Search and Grounded Retrieval."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.dependencies.tenant import get_tenant_context
from app.db.session import get_db_session
from app.knowledge.schemas import GroundedAnswerResult, SOPRetrievalResult
from app.knowledge.service import ITSOPKnowledgeService
from app.security.tenant import TenantContext

router = APIRouter(prefix="/knowledge/sops", tags=["knowledge"])


class SOPQueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)


@router.get(
    "/search",
    response_model=list[SOPRetrievalResult],
    summary="Search tenant-isolated IT-SOP documents and procedures",
)
def search_sops(
    query: Annotated[str, Query(min_length=1, max_length=200)],
    context: Annotated[TenantContext, Depends(get_tenant_context)],
    session: Annotated[Session, Depends(get_db_session)],
    limit: int = 3,
) -> list[SOPRetrievalResult]:
    service = ITSOPKnowledgeService.from_context(session, context)
    return service.retrieve_sops(query, limit=limit)


@router.post(
    "/answer",
    response_model=GroundedAnswerResult,
    summary="Generate an authoritative grounded response using matched IT-SOPs",
)
def answer_with_sops(
    body: SOPQueryRequest,
    context: Annotated[TenantContext, Depends(get_tenant_context)],
    session: Annotated[Session, Depends(get_db_session)],
) -> GroundedAnswerResult:
    service = ITSOPKnowledgeService.from_context(session, context)
    return service.generate_grounded_answer(body.query)
