# OpsPilot 架构决策与事实证据索引

本文将设计决策映射到当前代码、测试和历史材料。代码位置证明实现存在；若未有对应测试或真实环境记录，仍不能外推为已验证。

## 1. 产品与架构

| 决策/事实 | 当前证据 | 解释/边界 |
|---|---|---|
| 模块化单体 | `backend/app/main.py::create_app`、`backend/app/api/v1/router.py` | 一个 FastAPI app 持有 API、Agent、services；不是微服务 |
| 单 Agent，显式分支 | `backend/app/agent/workflow.py::AgentState`、`_build_graph`、route nodes | 当前 StateGraph 非循环规划器；多 Agent 没有价值证据 |
| LangGraph 仅编排，DB 是业务事实 | `WorkflowExecution`、`ServiceDeskRequest`、`ToolExecution` 模型；2D.1.3/2D.1.4 tests | 无 checkpointer；进程重启不能从中间图节点 resume |
| 当前业务切片 | `backend/app/api/v1/service_desk.py::submit_request/get_request` | 软件访问诊断、只读服务状态、Ticket fallback |
| 不将未来设计冒充 API | `docs/design/API_DESIGN.md` 的“已实现”与未来接口分区 | 文档中其他 ticket/RAG/approval endpoints 尚未实现 |
| 求职差异方向 | `docs/job_alignment/COMPETITIVENESS_ANALYSIS.md`、`docs/research/CAPABILITY_GAP.md` | OpsPilot 服务台数据权限/幂等闭环，应与 OmniEdge、Project Claw、Hybrid Planner 等既有作品互补 |

## 2. 数据库与租户决策

| 决策/事实 | 当前证据 | 测试/状态 |
|---|---|---|
| PostgreSQL + pgvector 为目标单一数据库 | ADR-002；`pyproject.toml` 的 psycopg/pgvector；`knowledge.py` Vector | 离线 SQL 和 SQLite 测试不能替代真实 PG |
| 未创建 Tenant ORM | `backend/app/db/models/` 全部模型 | tenant_id 作为业务表列；认证根身份仍需未来设计 |
| TenantContext 不来自请求数据 | `security/tenant.py::TenantContext/resolve_development_tenant`; `api/dependencies/tenant.py` | 只支持 development/test 配置；生产 resolver 不存在 |
| 重要关系复合外键隔离 tenant | `identity.py`, `tickets.py`, `workflow.py`, `service_desk.py` | `test_business_models.py` 在 SQLite 开 FK 验证；PG 未验证 |
| ToolExecution 租户幂等 | `ToolExecution.__table_args__` 中 `(tenant_id,tool_name,idempotency_key)` | tests 中同租户重复、跨租户/工具隔离；PG 并发未实跑 |
| Workflow lifecycle 共用规则+CAS | `domain/workflow_lifecycle.py`; `repositories/workflow_execution.py`; `services/workflow_execution.py` | Repository 直接调用和 Service 测试已有报告记录 |
| AuditLog 非数据库管理员级不可篡改 | `models/audit.py` ORM events | 管理员/直接 DB 连接仍可篡改；没有外部 WORM/signature |

## 3. Intake、幂等和事务决策

| 边界 | 代码证据 | 测试证据/限制 |
|---|---|---|
| Intake 作为业务事实入口 | `services/service_desk_intake.py::accept_request`、`repositories/service_desk_request.py` | `test_service_desk_request.py` 覆盖 hash 重放/冲突/原子创建 |
| 不在模型调用期持 DB 事务 | `api/v1/service_desk.py`、`agent/workflow.py::_load_request/_understand` | 图调用前短事务 claim，理解服务异步执行；PG 锁语义待验证 |
| Ticket fallback 幂等 | `services/ticket_fallback.py::create_or_get*`、`repositories/ticket.py` | `test_ticket_fallback.py` 与 result rollback tests；真实 PG unique race 未验证 |
| HTTP completion 原子 | `services/service_desk_result.py::ServiceDeskCompletionService.finalize` | Ticket、Workflow CAS/link、request outcome 同事务；CAS 失败 rollback test |
| PROCESSING/STARTED 安全停止 | `ServiceDeskQueryService.get`、`ToolExecution` ledger | API tests 验证 202/no replay；没有后台恢复/人工 UI |
| 外部 exactly-once 不承诺 | `agent/tools/execution.py` 登记→调用→结果分段 | 状态未知不能推断副作用不存在，人工对账为安全选择 |

## 4. 模型与工具决策

| 决策/事实 | 证据 | 限制 |
|---|---|---|
| Pydantic 结构化理解 | `agent/schemas.py::AccessIssueUnderstanding`; `agent/service.py` | provider 返回仍是不可信 JSON；Pydantic 校验不保证内容事实真实 |
| Fake 与真实 adapter 同一协议 | `agent/llm.py::LLMAdapter`, `FakeLLMAdapter`, `OpenAICompatibleLLMAdapter`; `factory.py` | Fake 是测试/演示；真实 API 未调用 |
| Deterministic allowlisted routing | `agent/workflow.py::_route` | LLM 不决定身份/授权/任意工具；目前只有 CRM/BUILD_CONSOLE 模拟目录 |
| Tool ledger | `agent/tools/execution.py::ServiceStatusToolExecutor`; `services/tool_execution.py` | 对本地只读 mock 的成功重放；不是外部写工具 exactly-once |
| Ticket 不代表权限变更 | `api/v1/service_desk.py::_business_outcome`; `TicketFallbackService` | 权限请求只交人工 IT，不执行授权，也没有 approval state machine |

## 5. API、安全、配置

| 决策/事实 | 证据 | 限制 |
|---|---|---|
| body 只接受 message | `api/schemas/service_desk.py::ServiceDeskRequestBody` (`extra=forbid`) | API tests 断言租户/部门注入被拒 |
| dev身份显式服务端配置 | `.env.example`; `core/config.py`; tenant dependencies | 不是正式认证；production 会拒绝 dev identity 配置 |
| Ticket department 只读服务端 Settings | `Settings.it_support_department_id`; `service_desk.py`; `ticket_fallback.py` | 必须预先存在同租户 department，不自动创建 |
| 错误只公开稳定安全信息 | `core/exceptions.py`; `services/exceptions.py` | 服务端日志仍需注意敏感信息与分级；本项不代表完整安全审计 |
| APIKey 用 SecretStr/env | `core/config.py`; `.env.example` | 未验证真实供应商调用；Key 不得进入文档/Git |
| HTTP request context 与结构化日志 | `core/middleware.py`, `logging_context.py`, `logging_setup.py`, `logging_filters.py` | pure ASGI middleware 注入/校验 Request ID；ContextVar token reset；最终 JSON 日志脱敏；没有 Agent span/OTel exporter |

## 6. 未采用/延迟的技术

| 技术 | 决策依据 | 当前事实 |
|---|---|---|
| Multi-Agent / A2A | ADR-004 默认单 Agent；当前有限流程 | 未实现；不是遗漏 |
| Qdrant | ADR-002 PostgreSQL+pgvector 单库 | 未引入；真实 pgvector 环境未验证 |
| Redis | ADR-007 单机阶段延后 | 当前没有明确吞吐/分布式锁需求 |
| Kubernetes / 微服务 | ADR-001 模块化单体，个人作品交付成本 | 当前无部署架构 |
| MCP | 用户长期候选能力，但本轮业务闭环优先 | 没有 MCP 协议 Server/Client |
| LangGraph checkpoint | 设计有可靠恢复方向 | 当前没有配置；graph_thread_id 不等于持久 checkpoint |
| OpenTelemetry exporter/UI | ADR-006 仅规划 SDK/可选外部 UI | `opentelemetry-api` 依赖存在不等于 instrumentation/trace pipeline |
| 真实 ITSM/权限写工具 | 安全和外部副作用边界 | 当前仅创建本地 Ticket 和只读模拟工具 |

## 7. 版本、测试与阶段资料索引

- 版本来源：`pyproject.toml`（范围）和 `uv.lock`（锁定）；交接主文列具体版本。不要用版本表替代运行环境重查。
- Migration 链：`0001_enable_vector.py` → `0002_core_business_models.py` → `0003_service_desk_request.py` → `0004_service_desk_outcomes_and_ticket_scope.py`。
- 模型结构/约束测试：`backend/tests/test_business_models.py`。
- Workflow/Tenant：`test_workflow_execution_repository.py`、`test_workflow_execution_service.py`、`test_tenant_context.py`。
- Agent：`test_agent_understanding.py`、`test_openai_compatible_adapter.py`、`test_agent_workflow.py`。
- 业务 API：`test_service_desk_api.py`、`test_service_desk_result.py`、`test_ticket_fallback.py`、`test_service_desk_request.py`。
- PostgreSQL 专项源文件：`test_tool_execution_postgres.py`，阶段主命令将其排除；没有真实 PostgreSQL 结果。
- 阶段报告：2A.1、2B、2B.1、2C.1（含 post-audit）、2C.2、2C.3、2D.1.1、2D.1.2、2D.1.3、2D.1.4；缺失报告见主交接附录。
- 设计/岗位资料：`docs/product/PRD.md`、`docs/research/CAPABILITY_GAP.md`、`docs/job_alignment/{JOB_REQUIREMENTS,JOB_SKILL_MATRIX,MVP_ACCEPTANCE,PRODUCT_SCOPE,TECH_STACK_DECISIONS,COMPETITIVENESS_ANALYSIS}.md`；这些有些是 Stage 3A 规划，应与当前实现表交叉阅读。
- 最新历史 test run：2D.1.4 报告 260 passed + 1 Alembic warning；本次交接没有重跑。

## 8. 不可推翻的工作方式约束

当前工作树不干净，项目主体中有很多 untracked 文件；新 Agent 必须先记录 Git 状态、对比本交接的审计基线，保留所有内容。禁止以 `git clean/reset/restore/stash` “整理”仓库。先审查再修改，真实测试与历史报告分开，SQLite/Fake/offline SQL 不得称为生产或 PostgreSQL 验收。未经明确授权不 stage/commit/push，不启动 Docker/WSL/PostgreSQL。
