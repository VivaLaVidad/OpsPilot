# OpsPilot 项目总交接

> 面向新接手的 AI Coding Agent。本文以当前源码、当前工作区和已存在的阶段材料为依据；规划能力不等于已实现能力。

**审计时间：** 2026-11-21

**项目目录：** `D:\Workspace\OpsPilot`

**分支：** `feature/stage-3b-infrastructure`

**HEAD：** `a724040c7623e35dfaf8e0276a29fd55f929c2f5`

本次为只读审计并新增四份交接 Markdown。未运行测试、静态检查、迁移或数据库操作；测试数字引用已有阶段报告，并在相关位置标为历史执行结果。没有 stage、commit、push。

## Part 1：项目定位

OpsPilot（Enterprise AI Workflow & Knowledge Operations Platform，企业级智能工单与知识运营 Agent 平台）面向企业内部 IT 服务台。目标用户包括遇到软件访问故障的员工、负责接单的 IT 支持人员，以及未来的部门/系统管理员。

当前纵向场景是：员工描述无法访问内部软件 → 服务端身份上下文与幂等 Intake → Pydantic 结构化理解 → LangGraph 单 Agent 条件路由 → 白名单本地只读服务状态工具，或澄清/人工 Ticket fallback → 持久化 Workflow、Tool ledger、请求结果 → 可重复读取。

选择企业软件访问服务台，是因为它自然包含非结构化输入、有限模型理解、确定性工具选择、故障转人工、事务和重复请求等真实业务问题；它能说明 Agent 如何受到业务规则约束。它不是已部署的企业产品，也没有对接真实 ITSM。与普通 CRUD 相比，当前切片加入状态工作流、LLM adapter、固定工具权限、幂等和未知副作用对账。与简单 Chatbot 相比，结果和执行事实持久化，重放不会再次调用 Agent。

原始 PRD 规划了知识问答/RAG、工单生命周期、高风险审批、知识治理、运营追踪等更大目标（`docs/product/PRD.md`）。当前只完成软件访问诊断与建单纵向切片；其他 PRD 内容仍是目标或设计。

## Part 2：用户真实目标与开发约束

用户的求职方向是中国大陆应届 AI Agent 应用工程师、大模型应用开发工程师、Python/AI 应用后端工程师和 AI Native 全栈工程师。项目核心定位是**能把 Agent 做成系统**，不把用户包装为算法研究员、资深架构师或有生产经验的工程师。

OpsPilot 应与用户已有项目互补：OmniEdge 已覆盖 Agent 业务工作流/多节点自动化；Project Claw 已覆盖多 Agent、MCP/交互工具方向；Hybrid Planner 已覆盖 LLM 与传统规划/算法融合（具体仓库对应关系曾被标记为待确认）。因此 OpsPilot 的差异化应放在企业 IT 服务台、业务数据边界、可靠工具执行、RAG 权限治理和评测证据，避免又做一个 Multi-Agent/议价自动化系统。

质量预期：岗位匹配；代码和设计可以被追问；安全、租户范围、事务、幂等、状态迁移、异常恢复有测试证据；每个简历说法有代码/测试/运行证据；不虚构性能指标，不把计划或 Fake 测试说成生产能力。

开发过程预期：专业判断而非附和；提高推进效率，不因非关键问题频繁中断；P0/P1 必须阻断；每阶段划清范围、验收与未验证事项；保留现有工作和决策记录；项目成熟后准备系统的面试材料。

用户希望交流保持及时，能从项目材料和现有代码查明的事项不要反复询问；同时不希望 Agent 为赶进度牺牲安全。最终交付目标还包括可演示项目、可分享 GitHub 作品集、架构/测试报告、Demo 录制指导、技术面试问答，以及分别适用于 AI Agent、AI Native 全栈、Python 大模型后端岗位的真实简历版本。发布路线是可靠本地版本管理 → 阶段成熟后 GitHub 私有验证 → 完整清理/文档/演示后再公开；本地提交不等于已配置 remote 或已发布。

技术选型不是清单打卡。Python、FastAPI、Pydantic、SQLAlchemy 2、PostgreSQL、Alembic、LangGraph、LLM API、Tool Calling、RAG、可观测性、Evaluation、RBAC、MCP、Redis 均是候选能力，须按业务收益和证据选择。MCP、多 Agent、A2A、Kubernetes、Redis、复杂 RAG、微服务不能为简历关键词而引入。

## Part 3：当前系统架构

```mermaid
flowchart LR
  Client[员工 API Client] --> API[FastAPI v1]
  API --> TD[TenantContext dependency\n仅 development/test 配置解析]
  API --> Intake[ServiceDeskIntakeService]
  Intake --> DB[(SQLAlchemy Session / DB)]
  Intake --> Req[ServiceDeskRequest + WorkflowExecution]
  API --> Graph[LangGraph StateGraph]
  Graph --> Understand[AccessIssueUnderstandingService]
  Understand --> Adapter[FakeLLM 或 OpenAI-compatible Adapter]
  Graph --> Route[确定性后端路由]
  Route --> Tool[allowlist: 本地只读 ServiceStatusTool]
  Tool --> Ledger[ToolExecutionService / ToolExecution]
  Graph --> Complete[ServiceDeskCompletionService]
  Complete --> Fallback[TicketFallbackService]
  Fallback --> Ticket[Ticket]
  Complete --> Req
  Complete --> DB
  API --> Replay[ServiceDeskQueryService]
  Replay --> Req
```

图中实线模块均有当前代码；真实 PostgreSQL 仍未运行验证。持久 LangGraph checkpoint、外部 ITSM、真实权限工具、RAG、审批和后台恢复是后续规划，不在图中冒充已实现。

```mermaid
sequenceDiagram
  participant E as Employee
  participant A as FastAPI
  participant I as Intake Service
  participant DB as SQLAlchemy DB
  participant G as LangGraph
  participant L as LLM Adapter
  participant T as Read-only Tool + Ledger
  participant C as Completion Service
  E->>A: POST message + Idempotency-Key
  A->>I: trusted TenantContext + normalized request
  I->>DB: 原始文本、WorkflowExecution、PROCESSING 同一事务
  I-->>A: created 或 existing Receipt
  alt 新请求
    A->>G: defer_finalization=true
    G->>DB: 读取请求并 CAS claim RUNNING
    G->>L: 结构化理解
    L-->>G: 不可信 JSON 候选
    G->>G: Pydantic 校验 + 确定性路由
    opt 白名单服务状态查询
      G->>T: 登记幂等 ToolExecution，再查询本地 Mock
      T-->>G: 已校验状态
    end
    G-->>A: 暂缓 Workflow 终态的图结果
    A->>C: 终态/工单/安全答复
    C->>DB: Ticket + Workflow CAS/link + 业务结果短事务
  else 重复请求
    A->>DB: 读取已存结果/处理中/待对账
  end
  A-->>E: 结果（未终态/未知副作用为 202）
```

## Part 4：真实技术栈与版本

版本来自 `pyproject.toml` 的约束和当前 `uv.lock` 的解析版本；是锁文件内容，不是部署验证。Python 约束 `>=3.11`，`.python-version` 为 3.12。

| 组件 | 声明/锁定版本 |
|---|---|
| FastAPI | `>=0.115,<1.0` / 0.163.1 |
| Pydantic | `>=2.8,<3.0` / 2.14.3 |
| pydantic-settings | `>=2.4,<3.0` / 2.16.3 |
| SQLAlchemy | `>=2.0,<3.0` / 2.1.9 |
| Alembic | `>=1.13,<2.0` / 1.20.1 |
| LangGraph | `>=1.2.24,<1.3.0` / 1.2.24 |
| psycopg[binary] | `>=3.2,<4.0` / 3.3.9 |
| pgvector | `>=0.3,<1.0` / 0.5.1 |
| structlog | `>=24.4,<26.0` / 25.5.0 |
| OpenTelemetry API | `>=1.27,<2.0` / 1.45.2；声明不等于 instrumentation |
| OpenAI SDK（llm extra） | `>=2.26,<3.0` / 2.54.0 |
| pytest / httpx | pytest 8.4.2 / httpx 0.28.1 |
| Ruff / MyPy | Ruff 0.17.5 / MyPy 1.20.2 |
| Uvicorn | 0.54.0 |

依赖和版本应以 `pyproject.toml`、`uv.lock` 重读为准。Fake 模式不用 Key；配置真实兼容 API 仍不代表真实服务调用已成功。

## Part 5：数据库模型与一致性

当前 ORM 注册 18 个映射类（`backend/app/db/models/`）。没有 Tenant ORM 根实体；`tenant_id` 是各业务表的 UUID 标识。

| 模型 | 职责 / 关键关系和约束 |
|---|---|
| User | 员工/主体；tenant/email 唯一、状态、软删除；`(id,tenant_id)` 唯一供复合关联使用 |
| Department | 服务队列/部门；tenant/name 唯一、`(id,tenant_id)` 唯一、父级关系 |
| Role / Permission | 角色与权限字典；Role tenant 范围；Permission 全局 key |
| UserRole / RolePermission | 多对多关联；有 tenant 范围唯一键，但所有关联并非都以复合 FK 强制 tenant 一致 |
| KnowledgeDocument | 文档元数据、owner department、status、active_version、classification；真实导入/检索未实现 |
| KnowledgeChunk | 文档版本/ordinal/chunk/可选 embedding；tenant/document 过滤基础；没有完整 RAG 链路 |
| Ticket | 请求人、部门、可选指派、类别/摘要/描述/优先级/状态、version、幂等键/hash、软删除；租户级幂等和 requester/department 复合 FK |
| TicketMessage | 工单消息、作者、类型和正文；当前切片未提供消息 API |
| TicketAssignment | 指派历史结构；完整分配服务未实现 |
| WorkflowExecution | Agent 执行业务事实、state、attempt、version/CAS、租户级 idempotency_key、request_hash、thread_id、ticket link |
| WorkflowCheckpoint | checkpoint payload 表结构存在；当前 LangGraph 未启用持久 checkpointer |
| ApprovalRequest | 审批状态、审批人、版本和时间结构存在；审批工作流尚未实现 |
| ToolExecution | 工具尝试账本；`(tenant_id,tool_name,idempotency_key)` 唯一，`(execution_id,tenant_id)` 指向 Workflow 复合 FK，含 request_hash/status/result/error |
| OutboxEvent | 事件/租约表结构；worker/发布器未实现 |
| ServiceDeskRequest | 原始员工文本、request_hash、requester、workflow、outcome/result/ticket/completed_at；业务回答事实源 |
| AuditLog | 审计记录和应用层禁止修改/删除的保护；数据库管理员级不可篡改未实现 |

Ticket 的 `version_id_col`/WorkflowExecution version 与业务状态 CAS 支持并发乐观冲突检测；ServiceDesk intake 使用 tenant + key/hash 复用或冲突；Ticket fallback 的幂等键为服务端 `service-desk:{request_uuid}`，hash 包含业务参数。数据库复合 FK 为最终关联边界之一，Service/Repository 仍进行租户范围校验。

测试证据：SQLite `PRAGMA foreign_keys=ON` 下执行 ORM/迁移 schema regression、Ticket 和 ToolExecution 约束行为、回滚测试。SQLite 不证明 PostgreSQL JSONB、pgvector、FK DDL、行锁、并发等待或事务隔离行为。Alembic `--sql` 是离线 SQL 生成，不是 migration execution。

迁移链：`0001_enable_vector`（创建扩展，downgrade 有意保留共享 extension）→ `0002_core_business_models` → `0003_service_desk_request` → `0004_service_desk_outcomes_and_ticket_scope`。0004 对旧请求设置 `NEEDS_RECONCILIATION`，不伪造答案或重放旧副作用。迁移历史和 PostgreSQL 实际应用状态必须由新环境单独确认。

## Part 6：Agent 设计

`backend/app/agent/workflow.py` 定义 `AgentState` 和 StateGraph。核心步骤是租户范围读取/claim、理解、确定性路由、只读工具调用、答复合成、Workflow 生命周期操作。条件边把诊断、澄清、工具查询、人工支持/Ticket 分流开。当前无多 Agent、持久 checkpointer、后台恢复。

实际节点名为 `load_request`、`understand`、`route`、`query_service_status`、`compose_result`、`finalize_workflow`。`AgentState` 只含本次运行的 request/tenant/requester/workflow IDs、版本/状态、文本、Pydantic 理解结果、后端 route decision、软件白名单标识、工具结果/ledger ID、clarification/error/outcome/response 等；不含 ORM Session。路径：START→load_request；已 claim 且有效→understand→route；路由决定是否 query_service_status；所有分支进入 compose_result→finalize_workflow→END。HTTP 的 `defer_finalization=True` 让 completion service 在图外将 Ticket、Workflow 和业务结果原子落库。`run()` 设置 recursion_limit=10；这限制图递归步数，不是通用 Agent loop/retry 框架。

`AccessIssueUnderstanding` 在 `agent/schemas.py` 用 Pydantic 限制软件标识、错误描述、影响范围、权限变更线索、置信度和澄清标记。LLM 原文先解析再验证；非法输出、超时或 provider 失败不触发工具副作用。`agent/llm.py` 提供同一 `LLMAdapter` Protocol 下的 Fake 与 OpenAI-compatible adapter；真实 adapter 依赖 llm extra 和密钥，但交接审计未做外部调用。

`agent/tools/service_status.py` 定义 CRM/BUILD_CONSOLE 的软件白名单和本地 Mock 数据；`tools/execution.py` 用 ToolExecutionService 先登记账本、调用只读工具、再保存经 schema 验证的结果。成功结果可按幂等 key 重放；相同 key 不同请求冲突；`STARTED`/未知状态不自动重跑。它不是外部系统 exactly-once。

后端规则控制租户、requester、department、软件目标、工具选择和数据库写入。模型没有这些身份/授权字段，不能直接产生 SQL、任意 URL、Shell 或权限修改。图状态只是单次调用数据，不是业务事实源；ServiceDeskRequest、WorkflowExecution、ToolExecution、Ticket 才是各自事实记录。数据库事务不覆盖模型/工具调用，以避免持有连接/锁跨网络延迟。

当前工具集仅本地只读模拟状态；权限申请只创建普通 Ticket 转人工，不更改权限，也无审批。

## Part 7：已实现 API

前缀由 Settings `API_V1_PREFIX` 指定，默认 `/api/v1`。实现路由位于 `backend/app/api/v1/service_desk.py`。

| Method / Path | 请求 | 成功/处理中响应 | 身份、幂等和错误 |
|---|---|---|---|
| POST `/api/v1/service-desk/requests` | `{"message":"..."}` + `Idempotency-Key` header；message 1–4000 字符，`extra=forbid` | `request_id`、`workflow_execution_id`、outcome、response、ticket_id、workflow_status、completed_at；PROCESSING/NEEDS_RECONCILIATION 为 202 | TenantContext 来自 development/test 服务端 Settings；同 key/hash 重放，无 key或冲突按 schema/domain 错误处理；生产 JWT/RBAC 未实现 |
| GET `/api/v1/service-desk/requests/{request_id}` | path UUID | 同一持久化 DTO；处理中或对账为 202 | 当前可信 tenant/requester 查询范围，不存在/跨范围同为 404 |
| GET `/api/v1/health` | 无 | 服务存活 | 不访问数据库 |
| GET `/api/v1/ready` | 无 | DB probe 状态 | 只有 SQLAlchemy 连接类异常为依赖 503；本轮未真实连数据库 |

服务台 API 主要错误边界：422 schema/message/Header 错误；409 幂等内容冲突、CAS 并发冲突或持久业务结果不可用；404 请求不存在或不属于当前租户/请求人；503 当前 tenant context 缺失或确认数据库断连。领域错误响应使用稳定 code/message/request_id，不把 SQL、凭据、内部异常堆栈送给客户端。具体映射在 `backend/app/core/exceptions.py`，租户范围 domain errors 在 `backend/app/services/exceptions.py` / `backend/app/domain/workflow_lifecycle.py`。

其他 docs 中列出的 login、知识库、ticket center、approval、trace/evaluation 等 API 是设计条目，不是当前实现。

## Part 8：事务与可靠性边界

```mermaid
flowchart TD
  T1[短 Intake 事务\nServiceDeskRequest + WorkflowExecution + PROCESSING] --> X[事务外 LLM / Graph / 本地工具]
  X --> T2[短 Completion 事务\nTicket 幂等写入 + Workflow CAS/link + 结果]
  T2 -->|任一失败| RB[整体数据库回滚]
  T2 -->|成功| DONE[持久终态供 GET/POST 重放]
  X -->|STARTED 结果未知| REC[NEEDS_RECONCILIATION / 202\n不自动重跑]
```

`get_db_session()` 创建/关闭 HTTP Session，但不会自动 commit 业务；Intake/Workflow/Tool/Ticket/Completion Service 明确各自短事务或要求清洁 Session。Repository 只做 tenant-scoped SQL，不拥有 commit/rollback。模型与本地 Mock 调用不在业务 DB 事务中。

`WorkflowExecutionService.transition()` 采用统一 lifecycle rules、expected state/version 条件和原子 version 更新；失败映射为冲突。completion 在单短事务中创建/replay Ticket，推进 workflow 到 `WAITING_USER` 并关联 ticket，写 ServiceDeskRequest 终态；CAS 失败则 Ticket 和答复一起回滚。

当前领域迁移白名单（`domain/workflow_lifecycle.py`）是：`QUEUED → RUNNING/CANCELLED`；`RUNNING → WAITING_USER/SUCCEEDED/FAILED/RETRYABLE/CANCELLED`；`WAITING_USER → RUNNING/CANCELLED`；`RETRYABLE → RUNNING/CANCELLED`。其中 WAITING_APPROVAL 虽在 enum/schema 和旧设计中存在，但当前没有被此状态规则开放；当前服务台也未实现审批中断。`TicketStatus` enum 包含 OPEN、TRIAGED、IN_PROGRESS、PENDING_APPROVAL、RESOLVED、CLOSED、ESCALATED，但除建单 OPEN 外，完整 Ticket 状态 Service/API 尚未交付。

可靠性边界：没有持久 Graph checkpoint、运行 worker、lease claim/resume 或人工对账 UI；崩溃的 PROCESSING/STARTED 不会被自动恢复。外部工具与数据库无法分布式原子提交，所以系统不承诺 exactly-once。PostgreSQL 并发保证必须实测后才能写。

## Part 9：测试与质量证据

测试组织与关键证据：

| 文件 | 主要证明 |
|---|---|
| `backend/tests/test_config.py` | 配置校验、生产默认凭据/身份防误用 |
| `backend/tests/test_health_api.py` | health/ready 区别、Session/异常边界 |
| `test_request_id_middleware.py`、`test_logging_context.py`、`test_logging_filters.py` | request ID/ContextVar、结构化日志输出和敏感信息过滤 |
| `test_business_models.py` | SQLite migration/schema、FK/unique/check、ToolExecution 幂等、CAS/回滚 |
| `test_tenant_context.py` | server-owned development/test tenant 与安全失败 |
| `test_workflow_execution_repository.py`、`test_workflow_execution_service.py` | requester/ticket 校验、合法状态迁移、CAS 和事务边界 |
| `test_service_desk_request.py` | Intake 持久化、幂等/hash、租户 FK、失败回滚 |
| `test_agent_understanding.py`、`test_openai_compatible_adapter.py` | Fake/adapter 结构化输出、超时和错误；HTTP 用 mock，不是真实 provider |
| `test_agent_workflow.py` | LangGraph 路由、只读工具 ledger、安全注入边界、STARTED 不重跑 |
| `test_ticket_fallback.py` | Ticket fallback 幂等、租户、部门 fail-closed、精确约束冲突 |
| `test_service_desk_result.py` | Ticket/Workflow/result 原子完成与 rollback |
| `test_service_desk_api.py` | HTTP POST/GET、成功、澄清、故障/权限建单、重放、跨租户与 202 |
| `test_tool_execution_postgres.py` | PostgreSQL 专项并发测试源码；没有实际执行 |

最近一次实际全量非 PostgreSQL测试记录来自 2D.1.4 实施任务：`uv run pytest backend/tests --ignore=backend/tests/test_tool_execution_postgres.py -p no:cacheprovider -q` 为 **260 passed，1 Alembic path_separator 弃用警告**。同一报告记录 Ruff、format、MyPy、uv lock 及 Alembic offline upgrade/downgrade 通过。**本次交接审计没有重新执行这些命令**，所以这里引用的是 2D.1.4 报告而非本轮实测。

本轮未执行真实供应商 API、真实 PostgreSQL、真实并发、Docker/Compose、端到端部署。Fake LLM 测试不证明真实模型质量；Mock Tool 测试不证明企业 ITSM 接入。Alembic offline SQL 不证明 upgrade/downgrade 在真实数据库成功。

## Part 10：能力矩阵

| 能力 | 状态 | 证据 | 限制 |
|---|---|---|---|
| FastAPI API / health | 已实现且有测试证据 | `main.py`、`api/v1/service_desk.py`、health/API tests | 仅现有服务台纵向 API |
| TenantContext | 已实现且有测试证据 | `security/tenant.py`、`api/dependencies/tenant.py`、tenant tests | development/test 设置，不是 JWT/RBAC |
| ORM 模型 / 迁移文件 | 已实现且有 SQLite 测试证据 | `db/models/`、migrations 0001–0004、`test_business_models.py` | PostgreSQL migration 未实跑 |
| PostgreSQL/pgvector | 已实现但验证不完整 | 配置、psycopg、Vector、offline SQL | 无真实连接、扩展、索引和并发验证 |
| Tenant-scoped Repository/Service | 已实现且有 SQLite 测试证据 | `repositories/`、`services/`、隔离 tests | 不是生产多租户认证 |
| LangGraph 单 Agent | 已实现且有 Fake 测试证据 | `agent/workflow.py`、workflow tests | 无 checkpoint/resume |
| LLM 接口 | 已实现且有测试证据 | Fake/兼容 API adapter tests | 本轮无真实供应商调用；JSON mode 非严格 provider schema guarantee |
| Tool Calling / 本地只读状态 | 已实现且有 Fake 测试证据 | `agent/tools/`、Tool ledger tests | 固定软件 Mock，无外部副作用集成 |
| ToolExecution 幂等账本 | 已实现且有 SQLite 测试证据 | `services/tool_execution.py`、model tests | PostgreSQL 并发未验证；不承诺 exactly-once |
| Ticket fallback | 已实现且有 SQLite/API 测试证据 | `ticket_fallback.py`、API tests、0004 | 仅本地/域内 Ticket，无 ITSM workflow |
| Human-in-the-loop 审批 | 仅有模型/设计结构 | `ApprovalRequest`、PRD/ADR | API、暂停、决策、恢复均未实现 |
| RAG | 仅设计/模型基础 | knowledge models/design | 无 ingestion/search/ACL retrieval/citation chain |
| MCP | 尚未实现 | 设计材料可能提及 | 无真实 MCP Server/Client 交互 |
| Multi-Agent | 尚未实现 | ADR 反而选择单 Agent | 当前业务不需要 |
| JWT/RBAC | 尚未实现 | PRD/design | 当前 resolver 仅 dev/test |
| Agent Trace | 已实现请求级日志，不是 Agent trace | middleware/logging | 无节点 span/真实 OTel export/UI |
| Agent Evaluation | 仅设计 | evaluation design | 无固定 Agent eval 数据集/报告 |
| Frontend | 尚未实现 | ADR 选择 React+Vite 候选 | 无当前前端源码/集成 |
| Docker 部署 | 仅配置存在，未验证 | `docker-compose.yml` | 主机既有 Docker/WSL I/O 风险，未启动 |

## Part 11：风险与技术债

### P1（下阶段前应解决/明确）

1. **PostgreSQL 真实验收缺失且 Docker/WSL 曾有严重 I/O 故障。** 历史对话记录 WSL 数据盘 EXT4 journal abort、只读 remount、containerd metadata 写失败和 I/O error。0001→0004 真实 upgrade/downgrade、pgvector、复合外键、unique/savepoint 并发均未实测；SQLite 不替代。禁止未经环境安全审查启动 Docker/WSL/PostgreSQL，更不允许 Factory Reset、prune、删 VHDX 或 unregister WSL。
2. **正式身份与授权未实现。** development/test TenantContext 不能暴露为生产入口；跨用户/部门授权要在 JWT/RBAC 前不能声称完成。
3. **处理中任务没有自动恢复。** POST 同步执行 Agent 的 HTTP 请求；进程中断可能留下 PROCESSING/RUNNING，用户重放不会重复启动，需人工对账。未来异步化前需设计 worker claim、lease 和恢复安全语义。
4. **真实模型和供应商边界未验收。** timeout/mock adapter tests 不说明中国大陆供应商兼容性、内容质量、token 成本或稳定性。

此外，`backend/app/api/v1/service_desk.py::submit_request` 捕获 Agent 运行期未预期异常后查询当前持久化 receipt；若异常发生在安全终态被写入之前，该请求可能仍显示 PROCESSING。该行为避免误报成功和重复副作用，但没有自动超时/接管规则。独立审查应判断哪些异常可安全写 FAILED，哪些必须保留为待对账；不能简单地把所有 PROCESSING 改成可重跑。

### P2（重要但不代表当前闭环失效）

1. Ticket fallback 没有正式 Ticket lifecycle API、队列 UI、SLA、assignment 或通知。
2. 当前模拟工具状态固定在进程本地，不是真实资产/服务监控。
3. 无 Agent spans、token/cost 汇总、固定 Eval 基准与 Bad Case 面板。
4. `pyproject.toml` 中有 OpenTelemetry API 依赖，但不代表已 instrumentation；需评估后续是否保留/使用。
5. Alembic `path_separator` 弃用警告来自测试记录；不阻塞功能，但后续可以在基础工具维护里收敛。
6. ORM 中多处 `tenant_id` 仍为无实体 FK 的 UUID，个别关联表不具复合 tenant FK；逐项审查后再处理，不能机械修改所有表。

### P0

本次只读交接未复测代码，依据已有审查/报告未确认证据表明存在新的 P0；这不是当前代码的完整新一轮安全审计。

### 文档与代码的已知差异

- `docs/design/SYSTEM_ARCHITECTURE.md` 仍使用 Next.js 前端方框；`docs/design/ADR.md` 的 ADR-008 后续将候选收敛到 React + Vite。当前没有前端源码，所以两者都是前端规划，不能说前端已选择并实现。后续统一架构图时以 ADR 决策为准并记录修订，不覆盖历史决策过程。
- `docs/product/PRD.md` 将 JWT/RBAC、RAG、审批/恢复等列为 MVP 核心；当前实际只交付单一服务台诊断/Ticket fallback 切片。PRD 是产品目标，不是实现清单。
- `docs/job_alignment/JOB_SKILL_MATRIX.md` 含 2D.1.4 之前的旧状态（如 LangGraph/API/Ticket 仍未实现）；应以源码和 2D.1.4 报告为最新功能状态，再安排一次按证据更新，不能把该旧矩阵当作当前项目盘点。
- `docs/IMPLEMENTATION_PLAN_V2.md` 已更新 2D.1.4 进度，但后续 A–H 阶段表仍是旧阶段划分；它是路线材料，不是当前精确阶段执行清单。
- 多份旧设计文档描述 PostgreSQL checkpointer、异步 worker/outbox、完整 Ticket 生命周期。当前代码有对应模型结构或规划描述，但没有实际 worker、checkpoint、审批 API 或自动恢复实现。

## Part 12：路线与优先级

| 优先级 | 阶段 | 价值、范围及验收 | 前置/风险 | 简历新增证据 |
|---|---|---|---|---|
| 必须优先 | 2D.1.4 独立代码审查与 PostgreSQL 环境安全评估 | 人工复核 API/事务/幂等；先确认安全、可丢弃的 PG 测试库授权保护；再做 0001→0004 migration、约束、rollback/re-upgrade 与并发测试 | Docker/WSL 曾 I/O 故障；本机环境恢复前禁止强行启动；需明确测试库保护，不能只看 localhost/name | 实现了可验证的 Postgres schema/并发测试，届时才可增加受限表述 |
| 高收益 | 真实供应商 adapter 验证 | 选择一种可配置模型供应商，密钥不进日志；结构化结果/timeout/错误端到端；用隐私安全用例，不承诺准确率除非评测 | 供应商 JSON mode 差异和网络/费用 | “接入并验证 X 兼容 API”，列证据/边界 |
| 高收益，分阶段 | Agent Evaluation + Trace | 固定人工标注小数据集，rule-based metrics、bad cases；先记录 node/model/tool latency/token，再评估 OTel/本地 trace UI | 必须先定义 ground truth；避免把 LLM judge 当唯一真值 | 可复现的任务/路由/工具指标和真实 trace |
| 高收益 | JWT/RBAC + 资源级授权 | 服务端认证主体、部门范围、每个 API 资源授权、跨部门负例 | 认证/权限是生产化前置；数据库约束不替代策略授权 | 证明 authZ 由后端执行，且有越权测试 |
| 之后 | RAG ingestion/retrieval | 知识导入、版本、hybrid search、ACL filtering、引用及固定检索 eval | pgvector 实际环境、ACL 生命周期和文档威胁模型 | RAG recall/citation/ACL evidence |
| 后续 | Async workflow recovery/HITL | 经论证后将同步 Agent 请求变为 worker/状态查询；针对 RUNNING/STARTED 做 lease、人工审批、恢复、outbox，故障注入 | 需 Postgres、checkpoint 生命周期与外部幂等协调 | 中断审批恢复及副作用安全证据 |
| 演示阶段 | React + Vite 中文后台 / Docker demo | 做单一可演示流程、API 驱动；部署需一键可复现 | UI 应建立在 API/身份合同稳定后；Docker 需安全恢复 | 全栈演示和部署流程 |
| 暂缓 | Redis | 仅在共享 rate limit/cache/租约有度量需求时 | 当前没有已证明的需求 | 暂无必要简历点 |
| 不值得当前做 | Multi-Agent、A2A、Kubernetes、微服务、真实权限修改工具 | 当前场景没有足够收益且扩大安全面/运维面 | 不能解决 PG验收、恢复与评测优先问题 | 不应为关键词实现 |

后续第一项建议：**先做 2D.1.4 独立代码审查（只读）**，核对结果状态/API 事务、安全身份和重复请求，然后单独准备 PG 测试环境授权保护设计。Docker/WSL 风险解除前不尝试启动实例；不能跳过真实数据库验收后就继续堆 Agent 能力。

## Part 13：新 Agent 接手说明

1. 完整阅读本文件及 `docs/handover/AGENT_QUICK_START.md`。
2. 第一条命令在 `D:\Workspace\OpsPilot` 执行 `git branch --show-current; git rev-parse HEAD; git status --short --untracked-files=all`，保存输出。
3. 识别所有已有 modified/untracked 文件；当前内容可能是项目主体。禁止 clean/reset/restore/stash，不覆盖或删除。
4. 先检查 2D.1.4 独立代码审查；不要假设上一轮报告可替代源码复核。
5. 不推翻 ADR 或租户/事务/幂等决策；先提出证据再讨论变更。
6. 每阶段先明确验收，按小闭环测试；最终只使用本轮实际执行结果。
7. 更新报告和访谈证据；不能把 Fake/SQLite/offline SQL/计划写成真实服务或生产验证。
8. 除用户明确授权外不 stage、commit、push，不启动 Docker/WSL/Postgres。

### 下一个 Agent 首条推荐任务

对 2D.1.4 做独立只读代码审查，并检查本地 PostgreSQL 安全验收的前置条件。审查范围优先 `api/v1/service_desk.py`、`services/service_desk_intake.py`、`services/service_desk_result.py`、`services/ticket_fallback.py`、`repositories/ticket.py`、`db/models/service_desk.py`、0004 migration 和对应测试。不要自动修复；输出真实代码路径、行为证据、缺陷等级、SQLite/PostgreSQL证据边界和下一步最小任务。Docker/WSL 故障风险解除与测试库销毁保护获明确授权以前，不连接或启动数据库。

### 可复制的新阶段 Prompt 草案

```text
你负责 OpsPilot 2D.1.4 独立代码审查（READ-ONLY）。先读 docs/handover/OPSPILOT_PROJECT_MASTER_HANDOVER.md、quick start 和当前 Git 状态；当前已有大量未提交/未跟踪项目文件，全部保留。审查 ServiceDesk POST/GET、Intake 与 Completion 事务、Ticket fallback 幂等、tenant-scoped GET、PROCESSING/STARTED 重放、0004 migration 与测试。不要修改文件、安装依赖、运行 PostgreSQL 专项测试、连接/启动数据库、Docker 或 WSL，不 stage/commit/push。可在安全判断后运行不产生持久外部数据的 SQLite 测试；先说明可能的写入副作用。本轮不重新实现功能。输出 PASS/PASS_WITH_LIMITATIONS/BLOCKED、逐项源码/测试证据、PostgreSQL 未验证事项和可执行的下一步验收计划，并在结束前复核 branch/HEAD/status。
```

## 附录 A：阶段历史与报告目录

| 阶段 | 当前证据/结果 | 记录与缺口 |
|---|---|---|
| Stage 3A 产品/技术定位 | 产品、岗位矩阵、范围和 ADR 已有 | `docs/job_alignment/STAGE_3A_REPORT.md`、`docs/product/PRD.md`、`docs/design/ADR.md` |
| 2A.1 基础生命周期 | 报告记录 14 passed；App-scoped Engine、Session 生命周期和 Ready 边界 | `docs/STAGE_3B_MILESTONE_2A1_REPORT.md`；独立 2A 总报告未见于当前 docs 清单 |
| 2B | 报告记录 31 passed；request ID、ContextVar、日志和脱敏 | `docs/STAGE_3B_MILESTONE_2B_REPORT.md` |
| 2B.1 | 工程基线、安全配置和环境一致性审查报告 | `docs/STAGE_3B_MILESTONE_2B1_REPORT.md`；报告包含当时环境限制 |
| 2B.2 Git 基线 | Git 日志当前显示 HEAD 是首个本地基线提交 `a724040c7623e35dfaf8e0276a29fd55f929c2f5`，message 为 `chore: establish OpsPilot stage 3B baseline` | 此次读取证明本地提交存在；当前大量后续工作仍未提交。远程列表为空（`git remote -v` 无输出） |
| 2C.1 | 报告记录 SQLite/metadata 约束模型实现；后置审计记录 tenant/idempotency 决策 | `docs/STAGE_3B_MILESTONE_2C1_REPORT.md`、`...POST_AUDIT_REPORT.md`；PostgreSQL 未验证 |
| 2C.2 | 报告记录 92 passed、2 skipped，两个为 PG 并发用例 | `docs/STAGE_3B_MILESTONE_2C2_IMPLEMENTATION_REPORT.md` |
| 2C.3 | 报告记录非 PG测试及 P1 写入边界整改；工程记录后续报 157 passed | `docs/STAGE_3B_MILESTONE_2C3_IMPLEMENTATION_REPORT.md`；`docs/knowledge/...2C3...md`；PG 未验证 |
| 2D.1.1 | 报告记录 180 passed；原始请求持久化与 Workflow 原子 Intake | `docs/STAGE_3B_MILESTONE_2D1_1_REPORT.md` |
| 2D.1.2 | 报告记录 219 passed；另一次 adapter focused tests 39 passed | `docs/STAGE_3B_MILESTONE_2D1_2_REPORT.md`；真实模型未调用 |
| 2D.1.3 | 报告记录 241 passed；单 Agent/只读 Mock/账本 | `docs/STAGE_3B_MILESTONE_2D1_3_REPORT.md`；无 API/checkpoint/Ticket |
| 2D.1.4 | 报告记录 260 passed, 1 warning；API/Ticket fallback/result replay/0004 offline checks | `docs/STAGE_3B_MILESTONE_2D1_4_REPORT.md`；PG 与真实 provider 未验证 |
| 2A、2B-0、2B.2.1 等单独报告 | 当前目录清单中没有若干同名独立报告 | 不编造；可能通过对话/审查记录存在，需用户资料或 Git 内容补齐 |

以上测试数字是不同阶段各自的历史结果，不应相加成为当前测试数。本次交接未重跑测试。

## 附录 B：审计开始时 Git 状态

截至审计开始，以下 tracked 路径为 modified：

```text
 M .env.example
 M README.md
 M backend/app/api/v1/health.py
 M backend/app/api/v1/router.py
 M backend/app/core/config.py
 M backend/app/core/exceptions.py
 M backend/app/db/base.py
 M backend/app/main.py
 M backend/migrations/env.py
 M backend/tests/test_config.py
 M backend/tests/test_health_api.py
 M docs/IMPLEMENTATION_PLAN_V2.md
 M docs/design/AGENT_DESIGN.md
 M docs/design/API_DESIGN.md
 M docs/design/DATABASE_DESIGN.md
 M docs/job_alignment/JOB_SKILL_MATRIX.md
 M pyproject.toml
 M uv.lock
```

审计开始时未跟踪路径（全清单；这些不是垃圾文件）：

```text
backend/app/agent/__init__.py
backend/app/agent/factory.py
backend/app/agent/llm.py
backend/app/agent/prompts.py
backend/app/agent/schemas.py
backend/app/agent/service.py
backend/app/agent/tools/__init__.py
backend/app/agent/tools/execution.py
backend/app/agent/tools/service_status.py
backend/app/agent/workflow.py
backend/app/api/dependencies/__init__.py
backend/app/api/dependencies/service_desk.py
backend/app/api/dependencies/tenant.py
backend/app/api/schemas/service_desk.py
backend/app/api/v1/service_desk.py
backend/app/core/canonical_json.py
backend/app/core/database_errors.py
backend/app/db/models/__init__.py
backend/app/db/models/audit.py
backend/app/db/models/enums.py
backend/app/db/models/identity.py
backend/app/db/models/knowledge.py
backend/app/db/models/service_desk.py
backend/app/db/models/tickets.py
backend/app/db/models/types.py
backend/app/db/models/workflow.py
backend/app/domain/workflow_lifecycle.py
backend/app/repositories/service_desk_request.py
backend/app/repositories/ticket.py
backend/app/repositories/tool_execution.py
backend/app/repositories/workflow_execution.py
backend/app/security/__init__.py
backend/app/security/tenant.py
backend/app/services/exceptions.py
backend/app/services/service_desk_intake.py
backend/app/services/service_desk_result.py
backend/app/services/ticket_fallback.py
backend/app/services/tool_execution.py
backend/app/services/workflow_execution.py
backend/migrations/versions/0002_core_business_models.py
backend/migrations/versions/0003_service_desk_request.py
backend/migrations/versions/0004_service_desk_outcomes_and_ticket_scope.py
backend/tests/test_agent_understanding.py
backend/tests/test_agent_workflow.py
backend/tests/test_business_models.py
backend/tests/test_openai_compatible_adapter.py
backend/tests/test_service_desk_api.py
backend/tests/test_service_desk_request.py
backend/tests/test_service_desk_result.py
backend/tests/test_service_exception_handlers.py
backend/tests/test_tenant_context.py
backend/tests/test_ticket_fallback.py
backend/tests/test_tool_execution_postgres.py
backend/tests/test_workflow_execution_repository.py
backend/tests/test_workflow_execution_service.py
docs/STAGE_3B_MILESTONE_2C1_POST_AUDIT_REPORT.md
docs/STAGE_3B_MILESTONE_2C1_REPORT.md
docs/STAGE_3B_MILESTONE_2C2_IMPLEMENTATION_REPORT.md
docs/STAGE_3B_MILESTONE_2C3_IMPLEMENTATION_REPORT.md
docs/STAGE_3B_MILESTONE_2D1_1_REPORT.md
docs/STAGE_3B_MILESTONE_2D1_2_REPORT.md
docs/STAGE_3B_MILESTONE_2D1_3_REPORT.md
docs/STAGE_3B_MILESTONE_2D1_4_REPORT.md
docs/knowledge/STAGE_3B_MILESTONE_2C2_ENGINEERING_NOTES.md
docs/knowledge/STAGE_3B_MILESTONE_2C3_ENGINEERING_NOTES.md
docs/knowledge/STAGE_3B_MILESTONE_2D1_3_INTERVIEW_NOTES.md
docs/superpowers/plans/2026-11-21-2d1-4-service-desk-api.md
```

本次只新增 `docs/handover/` 下的四份文件。工作区风险：tracked 修改包含多个阶段的代码/配置改动；未跟踪路径构成项目实现和报告主体；禁止清理、恢复或覆盖。

审计结束时复核：branch 仍为 `feature/stage-3b-infrastructure`，HEAD 仍为 `a724040c7623e35dfaf8e0276a29fd55f929c2f5`；`git remote -v` 无输出；暂存文件数为 0。`git status --short` 相对审计开始时的唯一新增项是 `?? docs/handover/`，该目录包含本次新建的四份文档。其他 tracked 修改和 untracked 清单未被本次修改；本次没有运行测试。

审计结束时的完整 `git status --short`：

```text
 M .env.example
 M README.md
 M backend/app/api/v1/health.py
 M backend/app/api/v1/router.py
 M backend/app/core/config.py
 M backend/app/core/exceptions.py
 M backend/app/db/base.py
 M backend/app/main.py
 M backend/migrations/env.py
 M backend/tests/test_config.py
 M backend/tests/test_health_api.py
 M docs/IMPLEMENTATION_PLAN_V2.md
 M docs/design/AGENT_DESIGN.md
 M docs/design/API_DESIGN.md
 M docs/design/DATABASE_DESIGN.md
 M docs/job_alignment/JOB_SKILL_MATRIX.md
 M pyproject.toml
 M uv.lock
?? backend/app/agent/
?? backend/app/api/dependencies/
?? backend/app/api/schemas/
?? backend/app/api/v1/service_desk.py
?? backend/app/core/canonical_json.py
?? backend/app/core/database_errors.py
?? backend/app/db/models/
?? backend/app/domain/workflow_lifecycle.py
?? backend/app/repositories/service_desk_request.py
?? backend/app/repositories/ticket.py
?? backend/app/repositories/tool_execution.py
?? backend/app/repositories/workflow_execution.py
?? backend/app/security/
?? backend/app/services/exceptions.py
?? backend/app/services/service_desk_intake.py
?? backend/app/services/service_desk_result.py
?? backend/app/services/ticket_fallback.py
?? backend/app/services/tool_execution.py
?? backend/app/services/workflow_execution.py
?? backend/migrations/versions/0002_core_business_models.py
?? backend/migrations/versions/0003_service_desk_request.py
?? backend/migrations/versions/0004_service_desk_outcomes_and_ticket_scope.py
?? backend/tests/test_agent_understanding.py
?? backend/tests/test_agent_workflow.py
?? backend/tests/test_business_models.py
?? backend/tests/test_openai_compatible_adapter.py
?? backend/tests/test_service_desk_api.py
?? backend/tests/test_service_desk_request.py
?? backend/tests/test_service_desk_result.py
?? backend/tests/test_service_exception_handlers.py
?? backend/tests/test_tenant_context.py
?? backend/tests/test_ticket_fallback.py
?? backend/tests/test_tool_execution_postgres.py
?? backend/tests/test_workflow_execution_repository.py
?? backend/tests/test_workflow_execution_service.py
?? docs/STAGE_3B_MILESTONE_2C1_POST_AUDIT_REPORT.md
?? docs/STAGE_3B_MILESTONE_2C1_REPORT.md
?? docs/STAGE_3B_MILESTONE_2C2_IMPLEMENTATION_REPORT.md
?? docs/STAGE_3B_MILESTONE_2C3_IMPLEMENTATION_REPORT.md
?? docs/STAGE_3B_MILESTONE_2D1_1_REPORT.md
?? docs/STAGE_3B_MILESTONE_2D1_2_REPORT.md
?? docs/STAGE_3B_MILESTONE_2D1_3_REPORT.md
?? docs/STAGE_3B_MILESTONE_2D1_4_REPORT.md
?? docs/handover/
?? docs/knowledge/
?? docs/superpowers/
```

## 附录 C：ORM 模型字段、关系与约束清单

以下从当前 `Base.metadata` 和 ORM 源码核对；主键均为 UUID `id`，时间戳混入字段除外。此表描述模型声明，不暗示迁移已经在 PostgreSQL 执行。

| ORM / 表 | 主要字段 | FK / 关系 | 唯一、检查与索引要点 |
|---|---|---|---|
| Department / `departments` | tenant_id, name, parent_id | parent_id→Department；users relationship | unique `(id,tenant_id)`、`(tenant_id,name)`；禁止自身 parent；index `(tenant_id,parent_id)` |
| User / `users` | tenant_id, department_id, email, display_name, status, token_version, deleted_at | department_id→Department；roles relationship | unique `(id,tenant_id)`、`(tenant_id,email)`；token_version≥0；index tenant+department/status |
| Role / `roles` | tenant_id, name, description | user_roles/role_permissions | unique `(tenant_id,name)`；name 非空 |
| Permission / `permissions` | key, description | role_permissions | unique `key`；当前权限 key 为全局字典 |
| UserRole / `user_roles` | tenant_id, user_id, role_id | user_id→User，role_id→Role | unique `(tenant_id,user_id,role_id)`；FK 为单列，租户一致性仍需要服务层/进一步 DB 约束 |
| RolePermission / `role_permissions` | tenant_id, role_id, permission_id | role_id→Role，permission_id→Permission | unique `(tenant_id,role_id,permission_id)`；FK 为单列 |
| KnowledgeDocument / `knowledge_documents` | tenant_id, owner_department_id, title, source_name, status, active_version, classification, deleted_at | owner_department_id→Department；chunks relationship | active_version 为 NULL 或正数；index tenant+status、tenant+department；department FK 当前单列 |
| KnowledgeChunk / `knowledge_chunks` | tenant_id, document_id, version, ordinal, content, metadata, embedding, content_hash | document_id→KnowledgeDocument | unique `(document_id,version,ordinal)`；version>0、ordinal≥0；index tenant+document；Vector 维度未固定 |
| Ticket / `tickets` | tenant_id, requester_id, department_id, assignee_id, category, summary, description, priority, status, sla_due_at, version, idempotency_key, request_hash, deleted_at | requester 和 department 为 tenant composite FK；assignee 单列 FK；messages/assignments/workflows/approvals relationships | unique `(id,tenant_id)`、`(tenant_id,idempotency_key)`；version>0、summary非空；index tenant+status+created、tenant+assignee+status |
| TicketMessage / `ticket_messages` | tenant_id, ticket_id, author_id, kind, body, redacted_body | ticket_id→Ticket，author_id→User | body 非空；index ticket+created、tenant |
| TicketAssignment / `ticket_assignments` | tenant_id, ticket_id, from_user_id, to_user_id, reason | ticket/user 单列 FK | index tenant、ticket+created；没有复合租户 FK |
| WorkflowExecution / `workflow_executions` | tenant_id, ticket_id, requester_id, graph_thread_id, state, current_node, attempt, lease_until, version, error_code, idempotency_key, request_hash | ticket 为 `(ticket_id,tenant_id)` composite FK；requester 单列 FK；下有 tool/checkpoint/approval | unique `(id,tenant_id)`、tenant+idempotency、tenant+graph_thread；attempt≥0、version>0；index state+lease、tenant+ticket |
| WorkflowCheckpoint / `workflow_checkpoints` | execution_id, checkpoint_key, payload | execution_id→WorkflowExecution | unique `(execution_id,checkpoint_key)`；key 非空；index execution+created；表存在但当前图不持久化 checkpoint |
| ApprovalRequest / `approval_requests` | tenant_id, execution_id, ticket_id, approver_id, status, action_summary, decision_comment, decided_at, version, expires_at | workflow/ticket/approver 当前为单列 FK | version>0；PENDING 与 decided_at 一致；index tenant+status、approver+status；审批服务/API未实现 |
| ToolExecution / `tool_executions` | tenant_id, execution_id, tool_name, idempotency_key, request_hash, status, result, error_code, started_at, finished_at | `(execution_id,tenant_id)` composite FK→WorkflowExecution | unique `(tenant_id,tool_name,idempotency_key)`；tool name 非空；index status、execution+created |
| OutboxEvent / `outbox_events` | tenant_id, event_key, aggregate_type/id, event_type, payload, status, attempts, available_at, lease_until, published_at, last_error_code | 无 aggregate FK（通用事件主体） | unique `(tenant_id,event_key)`；attempts≥0；index status+available、tenant；未实现 worker |
| ServiceDeskRequest / `service_desk_requests` | tenant_id, requester_id, submitted_text, request_hash, workflow_execution_id, outcome, result_text, ticket_id, completed_at | requester/workflow/ticket 均 tenant composite FK | unique `(tenant_id,workflow_execution_id)`；输入长度/hash长度/outcome/result/time consistency checks；index tenant+created、tenant+outcome+created |
| AuditLog / `audit_logs` | tenant_id, actor_id, actor_snapshot, action, resource_type/id, request_id, before/after summary, created_at | actor_id→User，可删除时置 NULL | index tenant+created、resource+created；ORM event 拒绝 update/delete，但非数据库级不可篡改 |

核验细节见 `backend/app/db/models/{identity,tickets,workflow,service_desk,knowledge,audit}.py`。SQLite 的 `test_business_models.py` 会打开外键并执行 migrations/schema behavior，但无法证明 PostgreSQL composite FK DDL、pgvector、JSONB、隔离级别和并发竞争行为。
