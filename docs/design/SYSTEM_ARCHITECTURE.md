# 系统架构

## 总体结构
模块化单体：Next.js控制台→FastAPI认证/API→应用服务→领域服务（工单/权限/知识）→PostgreSQL+pgvector；LangGraph运行在同一后端进程边界内，以持久化checkpoint执行；后台任务初期使用数据库outbox/worker，不引入Kafka。Redis非MVP必需，可后续用于限流/短租约缓存。MCP server作为独立可选进程暴露同一应用服务，不绕过授权。

```mermaid
flowchart TB
 FE[Next.js SaaS UI] -->|HTTPS JSON/SSE| API[FastAPI模块化单体]
 API --> AUTH[认证/RBAC/ACL]
 API --> APP[会话/工单应用服务]
 APP --> WF[LangGraph workflow]
 WF --> RET[检索服务]
 RET --> PG[(PostgreSQL + pgvector)]
 WF --> TOOL[受控工具/领域服务]
 TOOL --> PG
 WF --> LLM[模型适配器: Mock/兼容API]
 API --> OTEL[OpenTelemetry SDK]
 OTEL -->|可选| LF[Langfuse/OTLP collector]
 API --> OUTBOX[Outbox/worker]
 OUTBOX --> PG
```

## Agent数据流和工单生命周期
详见 [AGENT_DESIGN.md](AGENT_DESIGN.md)、[DATABASE_DESIGN.md](DATABASE_DESIGN.md)。同步请求只做输入校验、创建run并返回run_id；SSE用于只读进度推送，客户端断开不取消持久化任务。审批、解析大文件、评测通过后台任务处理。

```mermaid
stateDiagram-v2
 [*] --> OPEN
 OPEN --> TRIAGED
 TRIAGED --> IN_PROGRESS
 IN_PROGRESS --> PENDING_APPROVAL
 PENDING_APPROVAL --> IN_PROGRESS: approved
 PENDING_APPROVAL --> ESCALATED: rejected/expired
 IN_PROGRESS --> RESOLVED
 RESOLVED --> CLOSED
 IN_PROGRESS --> ESCALATED
```

```mermaid
sequenceDiagram
 participant E as 员工
 participant A as API/Workflow
 participant DB as PostgreSQL
 participant M as 管理员
 participant T as Tool
 E->>A: 请求高风险操作
 A->>DB: 保存checkpoint + approval(PENDING)
 A-->>E: WAITING_APPROVAL
 M->>A: 批准(decision/version)
 A->>DB: 锁定审批、写APPROVED与outbox
 A->>DB: 恢复run并重新授权
 A->>T: 幂等执行
 T-->>A: 结果
 A->>DB: 写execution、更新工单、checkpoint
 A-->>E: 执行结果
```

## 技术评估
| 技术 | 价值/选择 | 替代 | 成本与MVP |
|---|---|---|---|
| Python/FastAPI | 与目标栈、类型校验及异步API匹配 | Flask | 低；MVP选 |
| LangGraph | 显式状态、条件路由、持久checkpoint/interrupt | 手写状态机 | 中；仅在审批/恢复闭环选，避免通用Agent循环 |
| PostgreSQL/SQLAlchemy | 事务、关系约束、JSONB及pgvector同库 | SQLite | 中；MVP选Postgres，SQLAlchemy 2 |
| pgvector | 同库向量过滤与权限join | 本地内存索引/Qdrant | 低中；选一个存储，Qdrant不进MVP |
| Redis | 分布式缓存/限流/租约 | DB限流/outbox | 增运维组件；MVP不必需 |
| Embedding/Reranker | 语义召回/重排 | TF-IDF/BM25 | 模型成本与中文适配需测；embedding可配置，reranker后置 |
| Docker Compose | 可复现本地多进程部署 | 手动安装 | 低；MVP选 |
| SSE/WebSocket | 单向进度流用SSE即可 | 轮询/WebSocket | SSE轻；MVP选SSE或轮询，不引入WS |
| OpenTelemetry | 标准化trace/span/metrics | 自建日志 | 中；SDK选，collector可选 |
| Langfuse | trace UI、prompt/反馈管理 | Jaeger/OTel UI | 部署成本中；MVP先OTel+本地查询，Langfuse可选 |

同步边界：REST创建/读取/审批响应；异步边界：Agent长任务、文档索引、评测。异常统一Problem Details风格，写状态前验证转换；失败节点和重试次数落库。
