# Stage 3A 技术栈决策

| 领域 | 决策 | 收益 | 替代/成本与边界 |
|---|---|---|---|
| Python/FastAPI/Pydantic | 保留 | 应届目标岗位适配，类型化API和异步支持 | Flask更轻；MVP不做微服务 |
| PostgreSQL/SQLAlchemy/Alembic | 保留，Postgres作事实源 | 事务、约束、JSONB、向量同库 | SQLite易启但无法代表pgvector/并发路径 |
| pgvector | 唯一向量存储 | ACL join和关系数据同库 | Qdrant仅在规模/检索基准证明必要时替代，不双写 |
| LangGraph | 保留用于明确状态/interrupt/checkpoint | HITL和恢复可审查 | 简单问答用普通服务，不将所有动作Agent化 |
| Redis | Stage3A调整为可选非P0 | 可用于限流、缓存和分布式租约 | MVP数据库约束/outbox先承担；引入后需故障演练 |
| Celery | 不作为起步依赖 | 可避免Broker/worker额外部署 | DB outbox+独立worker足以演示；任务量验证不足再评估 |
| Embedding/Reranker | provider接口可配置；embedding是RAG所需；reranker做评测门控 | 支持国产/兼容API切换 | 离线Mock仅测试链路；真实embedding效果不可用Mock宣称 |
| MCP | P1工程增强，协议演示目标 | 工具互操作及招聘关键词 | 工具领域服务内部仍走授权API；MCP不作为权限边界 |
| React+TypeScript+Vite | Stage3A建议调整前端方向 | 轻量单页控制台、生态与招聘岗位匹配 | 第二阶段Next.js需改为Vite的原因：无需SSR/SEO，前后端分离部署简单；如已写Next代码则先评估迁移成本再落锤 |
| UI组件 | Ant Design优先评估 | 后台表格/表单/审批效率 | 自定义Tailwind更灵活但耗时；MVP优先交付 |
| SSE | 任务事件单向流 | 比WebSocket简单 | 重连用Last-Event-ID；无流时可轮询 |
| OpenTelemetry | SDK纳入P0 trace模型 | 标准span/metrics，可后接Langfuse | 外部collector/UI可选；防止采集敏感内容 |
| Docker Compose | 保留 | 一键启动Postgres/后端/前端/worker | Linux部署说明；密钥用env，不入镜像 |

本阶段调整决策：第二阶段Next.js改为候选React+Vite，因为该项目无SEO/SSR需求且API独立；正式切换前在Stage3B评估已写代码成本（目前暂无前端代码）。Redis/Celery继续延期；Langfuse为可选，不更换Postgres/pgvector/单Agent原则。详见ADR-008。
