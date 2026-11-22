"""Repository for tenant-scoped IT-SOP Knowledge Documents and Chunks."""

from __future__ import annotations

import hashlib
import re
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.enums import DocumentStatus
from app.db.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.knowledge.schemas import SOPRetrievalResult


class KnowledgeRepository:
    """Tenant-scoped persistence and lexical/semantic search for IT-SOP documents."""

    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self._session = session
        self._tenant_id = tenant_id

    def create_document(
        self,
        *,
        owner_department_id: UUID,
        title: str,
        source_name: str,
        status: DocumentStatus = DocumentStatus.READY,
        active_version: int = 1,
        classification: str = "INTERNAL",
    ) -> KnowledgeDocument:
        doc = KnowledgeDocument(
            id=uuid4(),
            tenant_id=self._tenant_id,
            owner_department_id=owner_department_id,
            title=title,
            source_name=source_name,
            status=status,
            active_version=active_version,
            classification=classification,
            deleted_at=None,
        )
        self._session.add(doc)
        self._session.flush()
        return doc

    def create_chunk(
        self,
        *,
        document_id: UUID,
        version: int,
        ordinal: int,
        content: str,
        metadata: dict[str, object] | None = None,
        embedding: list[float] | None = None,
    ) -> KnowledgeChunk:
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        chunk = KnowledgeChunk(
            id=uuid4(),
            tenant_id=self._tenant_id,
            document_id=document_id,
            version=version,
            ordinal=ordinal,
            content=content,
            chunk_metadata=metadata or {},
            embedding=embedding,
            content_hash=content_hash,
        )
        self._session.add(chunk)
        self._session.flush()
        return chunk

    def search_chunks(
        self,
        query: str,
        *,
        limit: int = 3,
        min_score: float = 0.15,
    ) -> list[SOPRetrievalResult]:
        """Perform tenant-isolated hybrid/lexical search across active SOP chunks."""
        # 1. Extract query tokens (alphanumeric and CJK terms)
        raw_tokens = re.findall(r"[\w]+|[\u4e00-\u9fff]{2,4}", query.lower())
        tokens = [t for t in raw_tokens if len(t) >= 2]
        if not tokens:
            return []

        # 2. Query active documents in this tenant
        stmt = (
            select(KnowledgeChunk, KnowledgeDocument)
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
            .where(
                KnowledgeChunk.tenant_id == self._tenant_id,
                KnowledgeDocument.tenant_id == self._tenant_id,
                KnowledgeDocument.status == DocumentStatus.READY,
                KnowledgeDocument.deleted_at.is_(None),
            )
        )
        rows = self._session.execute(stmt).all()

        results: list[tuple[float, SOPRetrievalResult]] = []

        for chunk, doc in rows:
            text = (chunk.content + " " + doc.title + " " + doc.source_name).lower()
            meta_keywords = [
                str(k).lower()
                for k in chunk.chunk_metadata.get("keywords", [])
                if isinstance(k, str)
            ]

            # Calculate TF / keyword overlap score
            hits: float = 0.0
            for token in tokens:
                if token in text:
                    hits += 1.0
                for kw in meta_keywords:
                    if token in kw or kw in token:
                        hits += 1.5

            if hits > 0:
                # Normalize score between 0.0 and 1.0
                score = min(1.0, hits / (len(tokens) + 1.0))
                if score >= min_score:
                    results.append(
                        (
                            score,
                            SOPRetrievalResult(
                                chunk_id=chunk.id,
                                document_id=doc.id,
                                title=doc.title,
                                source_name=doc.source_name,
                                content=chunk.content,
                                relevance_score=round(score, 3),
                                category=str(chunk.chunk_metadata.get("category", "IT_SOP")),
                            ),
                        )
                    )

        # Sort descending by relevance score
        results.sort(key=lambda r: r[0], reverse=True)
        return [r[1] for r in results[:limit]]

    def seed_default_sops(self, owner_department_id: UUID) -> list[KnowledgeDocument]:
        """Idempotently seed standard IT Service Desk SOPs for the tenant."""
        existing = list(
            self._session.scalars(
                select(KnowledgeDocument).where(
                    KnowledgeDocument.tenant_id == self._tenant_id,
                    KnowledgeDocument.deleted_at.is_(None),
                )
            ).all()
        )
        if existing:
            return existing

        seeded_docs: list[KnowledgeDocument] = []

        # SOP 1: VPN Access
        doc_vpn = self.create_document(
            owner_department_id=owner_department_id,
            title="企业内网 VPN 证书过期与客户端接入排障规范",
            source_name="SOP-NET-01-VPN-Access.md",
        )
        self.create_chunk(
            document_id=doc_vpn.id,
            version=1,
            ordinal=0,
            content=(
                "【VPN 证书过期排障】员工访问内网系统提示 VPN 客户端证书过期或 TLS 失败时：\n"
                "1. 请登录 IT 自助服务门户 https://it.internal/vpn-cert 重新申请有效证书；\n"
                "2. 下载 .p12 格式证书后双击导入系统钥匙串或客户端配置目录；\n"
                "3. 重启 WireGuard / AnyConnect 客户端，输入工号与双因子认证 (MFA) 动态码连接；\n"
                "4. 若连续 3 次失败账号将锁定 15 分钟，锁定后请联系 IT 统一服务台 (分机 8001)。"
            ),
            metadata={
                "keywords": ["vpn", "证书", "内网", "连接", "tls", "mfa"],
                "category": "NETWORK",
            },
        )
        seeded_docs.append(doc_vpn)

        # SOP 2: Figma SaaS Access
        doc_figma = self.create_document(
            owner_department_id=owner_department_id,
            title="Figma 企业组织席位分配与访问受限排查流程",
            source_name="SOP-SAAS-04-Figma-Access.md",
        )
        self.create_chunk(
            document_id=doc_figma.id,
            version=1,
            ordinal=0,
            content=(
                "【Figma 席位排查】员工访问 Figma 提示‘Viewer-restricted’或‘Seat limit’时：\n"
                "1. 确认是否已由直属主管在 OA 权限流中发起‘Figma 编辑者席位’审批；\n"
                "2. 组织席位遵循按需分配原则，未分配编辑者席位的用户默认仅有只读权限；\n"
                "3. 若提示组织席位已满，系统将自动发起 IT 支持工单由软件管理员按席位池调配；\n"
                "4. 紧急设计项目可通过企微加签流向 IT 负责人申请临时 48 小时编辑席位。"
            ),
            metadata={
                "keywords": ["figma", "席位", "权限", "编辑者", "组织", "设计"],
                "category": "SAAS",
            },
        )
        seeded_docs.append(doc_figma)

        # SOP 3: CRM SSO
        doc_crm = self.create_document(
            owner_department_id=owner_department_id,
            title="CRM 客户管理系统单点登录 (SSO) 与鉴权失败处理指引",
            source_name="SOP-CRM-02-SSO-Login.md",
        )
        self.create_chunk(
            document_id=doc_crm.id,
            version=1,
            ordinal=0,
            content=(
                "【CRM 单点登录故障排查】员工登录 CRM 提示 SAML 校验失败或 403 权限不足：\n"
                "1. 请先检查本网段是否为公司合规内网或有效 VPN 隧道（禁止外部公网直连）；\n"
                "2. 清除浏览器对 *.corp-crm.internal 的 Cookie 与 Storage 后重新跳转；\n"
                "3. 确认入职审批流程是否已正式归档，新入职员工账号生效后 2 小时完成角色同步；\n"
                "4. 若系统返回 500/502 错误，表明集群可能中断，系统将自动记录并创建 IT 工单。"
            ),
            metadata={
                "keywords": ["crm", "sso", "登录", "saml", "403", "权限", "单点登录"],
                "category": "BUSINESS",
            },
        )
        seeded_docs.append(doc_crm)

        return seeded_docs
