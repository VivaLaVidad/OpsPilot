# OpsPilot Milestone 2D.1.4 验收报告

## 结论

`PASS_WITH_LIMITATIONS`

本阶段交付了企业内部软件访问问题的服务台 API 闭环：可信租户上下文、幂等 Intake、结构化理解、LangGraph 单 Agent、只读服务状态查询、失败/权限问题 Ticket fallback、持久化结果查询。重复请求不会重复执行 Agent；Ticket 使用服务端配置的部门并由数据库租户约束保护。

真实 PostgreSQL 迁移与并发语义、真实模型供应商端到端请求、正式 JWT/RBAC、外部 ITSM 仍未验证或实现。本报告不将 SQLite 和 Alembic offline SQL 结果描述为 PostgreSQL 集成通过。

## API 与处理语义

- `POST /api/v1/service-desk/requests`：要求 `Idempotency-Key`，请求只接受 `message`，拒绝 `tenant_id`、`requester_id`、`department_id` 等客户端身份/权限字段。响应包括 request/workflow ID、outcome、答复和可选 ticket ID。
- `GET /api/v1/service-desk/requests/{request_id}`：仅在当前可信开发/测试租户和 requester 范围内读取持久化结果；不存在或不属于当前范围时返回一致的 Not Found。
- Intake 先将原始输入、WorkflowExecution 和 `PROCESSING` 状态持久化，再在事务之外运行模型/图。唯一键重放读取原请求状态，不会再次调用模型或工具；相同 key 不同内容返回冲突。
- 已产生 `ToolExecution.STARTED` 且结果未知的重复请求返回 `NEEDS_RECONCILIATION`（HTTP 202），不重跑工具。`PROCESSING` 也以 202 返回。终态以存储结果为准。
- Agent 根据可信 TenantContext 的 requester 执行。Ticket fallback 只使用服务端 `IT_SUPPORT_DEPARTMENT_ID`；未配置、部门不存在或部门不属于当前租户时安全失败，不创建 Ticket。
- LLM 超时/结构化结果不合法、工具异常等不会被转换为“已解决”；不会因此创建无业务依据的 Ticket。可创建 Ticket 的业务分支包含无法访问/权限不足、服务故障/未知服务状态及不支持的软件场景。需要澄清的请求不会建单。
- 创建 Ticket、Workflow 状态关联和 ServiceDeskRequest 结果通过受控服务事务完成；持久化失败不会返回虚假的成功结果。

## 状态和恢复边界

- `ServiceDeskRequest.outcome` 是 API 可恢复结果来源；Graph State/checkpoint 不作为业务事实源。
- 初始化 `PROCESSING` 与 WorkflowExecution 创建在一个短事务内完成；LLM/Graph 执行在事务外。
- 完成阶段由 Service 使用 Ticket、Workflow 和 ServiceDeskRequest 写入事务；失败回滚后不会写入终态成功结果。
- 重放时：`PROCESSING` 返回 202；已有终态返回存储结果；账本中存在 `STARTED` 但无法证明外部副作用结果时转为/呈现 `NEEDS_RECONCILIATION`，等待人工核对。
- 当前没有自动恢复或自动重试未完成 Graph。该限制是有意的：避免未知外部副作用被重复执行。现有服务状态查询是只读工具；本阶段没有执行真实权限修改。

## 数据库变更

新增 `0004_service_desk_outcomes_and_ticket_scope`，父迁移为 `0003_service_desk_request`。迁移增加持久化 outcome/result/ticket/completed 时间、状态约束和索引，并强化 Ticket、WorkflowExecution、ServiceDeskRequest 的租户复合外键。对已有 0003 ServiceDeskRequest 行使用 `NEEDS_RECONCILIATION` 明确标记不可自动重放的历史请求，不伪造成功结果。

SQLite migration/schema regression 与外键行为测试通过；Alembic upgrade head 和 0004 到 0003 downgrade 的 PostgreSQL dialect **offline SQL** 均生成成功。未连接 PostgreSQL、未执行真实迁移，也未启动 Docker/WSL。

## 验证证据

最终代码变更后执行：

| 检查 | 结果 |
| --- | --- |
| `uv run pytest backend/tests --ignore=backend/tests/test_tool_execution_postgres.py -p no:cacheprovider -q` | 260 passed；1 条 Alembic `path_separator` 弃用警告 |
| `uv run ruff check backend` | 通过 |
| `uv run ruff format --check backend` | 81 files already formatted |
| `uv run mypy backend/app` | 58 source files，无问题 |
| `uv lock --check` | 通过 |
| `uv run alembic upgrade head --sql` | 通过，仅生成离线 SQL |
| `uv run alembic downgrade 0004_service_desk_outcomes_and_ticket_scope:0003_service_desk_request --sql` | 通过，仅生成离线 SQL |

关键新增测试覆盖 Ticket 幂等创建与重放、请求内容冲突、错误部门/租户拒绝、业务 API 的成功/建单/澄清/故障分支、重复请求不重复调用、状态读取租户隔离、运行中与 STARTED 对账返回、工作流 Ticket 事务回滚，以及 deferred-finalization 的状态行为。PostgreSQL 专用并发测试未运行。

## 能力与限制

**已实现且有非 PostgreSQL 测试证据：** 单 Agent 服务台业务闭环、Pydantic 结构化理解、LangGraph 条件路由、只读白名单工具、Ticket fallback、租户范围查询、请求与工具幂等记录、业务结果持久化与稳定重放、异常/不确定状态安全呈现。

**尚未实现或未验证：** 正式 JWT/RBAC；生产多租户认证；真实 PostgreSQL migration/FK/并发验证；外部 ITSM；真实权限变更和审批；自动恢复/重试；RAG；MCP；生产 Agent Trace/Evaluation；前端演示。OpenAI-compatible adapter 是否可用仍取决于实际 API Key/供应商，本轮闭环测试使用 Fake LLM/Fake Tool。

## 变更文件

本阶段新增/调整文件包括：

- 后端：`backend/app/api/v1/service_desk.py`、`backend/app/api/v1/router.py`、`backend/app/api/schemas/service_desk.py`、`backend/app/api/dependencies/agent.py`、`backend/app/agent/workflow.py`、`backend/app/services/service_desk_intake.py`、`backend/app/services/service_desk_result.py`、`backend/app/services/ticket_fallback.py`、`backend/app/repositories/service_desk_request.py`、`backend/app/repositories/ticket.py`、`backend/app/repositories/tool_execution.py`、`backend/app/repositories/workflow_execution.py`、`backend/app/db/models/service_desk.py`、`backend/app/db/models/ticket.py`、`backend/app/db/models/workflow.py`、`backend/app/db/models/identity.py`、`backend/app/db/base.py`、`backend/app/core/config.py`、`backend/app/core/exceptions.py`、`backend/app/main.py`、`backend/migrations/env.py`。
- 迁移与测试：`backend/migrations/versions/0004_service_desk_outcomes_and_ticket_scope.py`、`backend/tests/test_service_desk_api.py`、`backend/tests/test_service_desk_result.py`、`backend/tests/test_ticket_fallback.py`、`backend/tests/test_agent_workflow.py`、`backend/tests/test_business_models.py`、`backend/tests/test_service_exception_handlers.py`。
- 配置与文档：`.env.example`、`README.md`、`docs/IMPLEMENTATION_PLAN_V2.md`、`docs/design/AGENT_DESIGN.md`、`docs/design/API_DESIGN.md`、`docs/design/DATABASE_DESIGN.md`、`docs/knowledge/STAGE_3B_MILESTONE_2D1_3_INTERVIEW_NOTES.md`、`docs/superpowers/plans/2026-11-21-2d1-4-service-desk-api.md`。

仓库在本阶段开始前已有未提交及未跟踪文件；上表是本阶段涉及范围，不代表此前整个工作区文件清单。没有暂存、提交或推送。

## Git 与停止点

- 分支：`feature/stage-3b-infrastructure`
- HEAD：`a724040c7623e35dfaf8e0276a29fd55f929c2f5`
- 本阶段未执行 Git stage/commit/push、数据库连接、真实 migration 或 Docker/WSL 操作。
- 工作区保留原有未提交内容及本阶段工作，等待人工审查；不进入下一里程碑。
