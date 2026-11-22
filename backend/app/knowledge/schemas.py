"""Pydantic schemas for IT-SOP Knowledge Document Retrieval and Grounding."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SOPRetrievalResult(BaseModel):
    """A matched IT-SOP knowledge chunk with provenance and relevance score."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    chunk_id: UUID
    document_id: UUID
    title: str
    source_name: str
    content: str
    relevance_score: float = Field(ge=0.0, le=1.0)
    category: str = "IT_SOP"


class GroundedAnswerResult(BaseModel):
    """An authoritative answer synthesized with explicit IT-SOP citations."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    answer: str
    has_grounding: bool
    citations: list[str]
    matched_chunks: list[SOPRetrievalResult]
