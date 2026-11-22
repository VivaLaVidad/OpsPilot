"""Versioned knowledge document metadata and chunks; no arbitrary vector dimension."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.db.base import Base, TimestampMixin
from app.db.models.enums import DocumentStatus
from app.db.models.types import JSON_VALUE, enum_type

if TYPE_CHECKING:
    from app.db.models.identity import Department


class KnowledgeDocument(TimestampMixin, Base):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_department_id"],
            ["departments.id"],
            name="fk_knowledge_documents_owner_department",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "active_version IS NULL OR active_version > 0", name="active_version_positive"
        ),
        Index("ix_knowledge_documents_tenant_status", "tenant_id", "status"),
        Index(
            "ix_knowledge_documents_tenant_department",
            "tenant_id",
            "owner_department_id",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    owner_department_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_name: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[DocumentStatus] = mapped_column(
        enum_type(DocumentStatus, "document_status"), nullable=False, default=DocumentStatus.DRAFT
    )
    active_version: Mapped[int | None] = mapped_column(Integer)
    classification: Mapped[str] = mapped_column(String(40), nullable=False, default="INTERNAL")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    chunks: Mapped[list[KnowledgeChunk]] = relationship(
        back_populates="document", cascade="all, delete-orphan", passive_deletes=True
    )
    owner_department: Mapped[Department] = relationship()


class KnowledgeChunk(TimestampMixin, Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "version", "ordinal", name="uq_knowledge_chunks_document_version_ordinal"
        ),
        ForeignKeyConstraint(
            ["document_id"],
            ["knowledge_documents.id"],
            name="fk_knowledge_chunks_document",
            ondelete="CASCADE",
        ),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        Index("ix_knowledge_chunks_tenant_document", "tenant_id", "document_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    document_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON_VALUE, nullable=False, default=dict
    )
    embedding: Mapped[list[float] | None] = mapped_column(Vector(dim=None))
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)

    document: Mapped[KnowledgeDocument] = relationship(back_populates="chunks")
