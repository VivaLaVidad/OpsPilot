# OpsPilot Milestone 2C.3 实施报告

## 结论

**PASS_WITH_LIMITATIONS**。WorkflowExecution 生命周期服务、开发环境可信 requester 解析、租户隔离、幂等创建、状态迁移和测试已实现。SQLite 测试与静态质量门禁通过。PostgreSQL 真实迁移与并发行为未验证；本阶段没有公开业务 API、正式认证或 Agent 执行器。

## 本阶段范围

复用现有 WorkflowExecution 数据模型、唯一约束、ToolExecution 服务及租户 Repository，建设可供后续服务台 Agent 调用的最小执行生命周期。没有修改 `0001` / `0002` migration，也没有新增数据库字段或 migration。

## 修改文件与原因

- `.env.example`：增加注释形式的 `DEVELOPMENT_ACTOR_ID` 示例，不提供实际 UUID 或凭据。
- `backend/app/core/config.py`：增加 UUID 类型的 `development_actor_id`；production 环境禁止配置开发 actor。
- `backend/app/security/tenant.py`：development/test resolver 要求显式 tenant 与 actor 配置，返回 `source="development_config"` 的上下文；这不代表 verified authentication。
- `backend/app/core/canonical_json.py`：抽取递归 JSON 校验和稳定 SHA-256 计算共用函数。
- `backend/app/services/tool_execution.py`：复用共用 JSON 规范化；保留 ToolExecution 原有语义哈希字段和序列化参数。
- `backend/app/repositories/workflow_execution.py`：增加租户范围幂等查询、创建和基于 tenant/id/version/state 条件的 CAS 状态更新；Repository 不提交或回滚。
- `backend/app/services/workflow_execution.py`：新增 WorkflowExecution 创建/读取/迁移服务和冻结 DTO。
- `backend/app/services/exceptions.py`、`backend/app/core/exceptions.py`：增加 requester 与 Workflow 状态迁移安全异常映射；既有 ToolExecution 映射保留。
- `backend/tests/test_config.py`、`backend/tests/test_tenant_context.py`、`backend/tests/test_service_exception_handlers.py`：覆盖配置、可信上下文和公开错误响应。
- `backend/tests/test_workflow_execution_service.py`：新增 34 个 SQLite 服务测试。
- `README.md`：修正过期进度描述和开发身份说明。
- `docs/IMPLEMENTATION_PLAN_V2.md`：仅增加当前实际进度记录，保留原 A-H 路线。
- `docs/job_alignment/JOB_SKILL_MATRIX.md`：区分 OpsPilot 已实现能力与其他项目线索/未来计划。
- `docs/knowledge/STAGE_3B_MILESTONE_2C3_ENGINEERING_NOTES.md`：记录边界、取舍和后续认证事务注意事项。

实现前工作区已有多项未提交和未跟踪文件。本报告只列出本阶段触及的路径，不代表其他已有变更归属本阶段；全部原有工作区内容均予以保留。

## 新增接口

### Repository

`WorkflowExecutionRepository(session, tenant_id)`：

- `get(execution_id)` / `get_for_update(execution_id)`：条件包含 `id` 和 `tenant_id`。
- `get_by_idempotency_key(key)` / `get_by_idempotency_key_for_update(key)`：条件包含 `tenant_id` 和幂等键。
- `create(...)`：使用 Repository tenant 写入，不接收任意 tenant_id。
- `transition(...)`：CAS 更新包含 `id`、`tenant_id`、`expected_version`、`expected_state`；版本递增在 SQL 中完成。
- `is_idempotency_constraint_violation(error)`：仅识别 `uq_workflow_tenant_idempotency`（SQLite 使用对应列签名）。其他 IntegrityError 原样传播。

Repository 不拥有 Session 生命周期，不调用 commit/rollback。

### Service

`WorkflowExecutionService(session)`：

- `create_or_get(context, idempotency_key, workflow_type, request_data, ticket_id=None, workflow_version="v1")`
- `get(context, execution_id)`
- `transition(context, execution_id, target, expected_version, error_code=None)`

Service 入口要求 Session 没有活动事务，并由 Service 使用 `session.begin()` 负责事务提交和异常回滚。返回 `WorkflowExecutionReceipt`，不暴露 ORM 对象。请求内容只用于计算 hash，不持久化原始输入。

## 身份与租户边界

- tenant 和 actor 只从应用 `Settings` 解析，不读 body、header 或 query 参数。
- `DEVELOPMENT_TENANT_ID`、`DEVELOPMENT_ACTOR_ID` 均要求显式 UUID；缺少时 resolver fail closed。
- production 配置任一 development 身份都会被拒绝。
- 创建前 Service 在自有事务中验证 User 同时满足 ID、tenant、`ACTIVE`、`deleted_at IS NULL`。
- 可选 Ticket 同时校验 ID、tenant 和未软删除；跨租户与不存在统一映射为 Workflow not found。
- requester 不匹配的同 tenant 幂等请求统一返回 NotFound，避免暴露他人执行记录。
- 这是 development/test 身份注入，不是 JWT、RBAC、verified_auth 或生产级多租户认证。

## 幂等和事务

请求 hash 使用共用 canonical JSON：递归验证 JSON 值、拒绝非有限浮点数和非字符串对象键、UTF-8、Unicode 保留、按键排序、紧凑分隔符、SHA-256。Workflow 指纹包括 requester、可选 ticket、workflow_type、request_data、workflow_version 和内部 schema version；不含时间、随机 ID 或 HTTP 头。WorkflowExecution 现有 schema 没有 workflow_type/payload 列，因此 workflow_type 仅参与指纹，不伪称已持久化；graph thread ID 由服务端生成。

同 tenant / key / 同 requester / 同 hash 返回原 Receipt；同 requester 但 hash 不同返回 `IdempotencyConflict`；不同 requester 返回统一 NotFound；不同 tenant 的同名 key 相互隔离。创建使用目标唯一约束 + nested savepoint 处理竞争插入，并只捕获目标约束。SQLite 测试验证顺序和受控 savepoint 冲突路径；没有据此宣称 PostgreSQL 并发语义已经通过。外部副作用 exactly-once 不属于本服务承诺。

## 状态迁移表

| 当前状态 | 允许目标状态 | attempt 规则 |
|---|---|---|
| QUEUED | RUNNING、CANCELLED | 进入 RUNNING 时加 1 |
| RUNNING | WAITING_USER、SUCCEEDED、FAILED、RETRYABLE、CANCELLED | 不增加 |
| WAITING_USER | RUNNING、CANCELLED | 恢复 RUNNING 不增加 |
| RETRYABLE | RUNNING、CANCELLED | 重新进入 RUNNING 时加 1 |
| WAITING_APPROVAL | 无（保留给未来 Approval Service） | 不适用 |
| SUCCEEDED、FAILED、CANCELLED | 无（终态） | 不适用 |

每次有效迁移要求 expected_version；Service 先检查读取到的版本和状态，Repository 再执行带租户、状态、版本条件的 CAS 并递增 version。CAS 行数为 0 或显式版本不匹配映射为 `ConcurrentExecutionUpdate`（409）。本阶段没有 worker、lease 领取或自动重试执行器；`current_node` 不会伪装成 LangGraph 节点。

## 测试与质量门禁

执行命令：

```text
uv run pytest backend/tests/test_business_models.py backend/tests/test_config.py backend/tests/test_health_api.py backend/tests/test_logging_context.py backend/tests/test_logging_filters.py backend/tests/test_request_id_middleware.py backend/tests/test_service_exception_handlers.py backend/tests/test_tenant_context.py backend/tests/test_workflow_execution_service.py -q
uv run ruff check .
uv run ruff format --check .
uv run mypy backend/app
git diff --check
```

结果：

- 非 PostgreSQL 测试文件：**129 passed**，包括新增 Workflow Service 测试；出现两条依赖弃用警告（Starlette/httpx 与 Alembic `path_separator`）。
- `ruff check .`：通过。
- `ruff format --check .`：84 个文件已格式化，通过。
- `mypy backend/app`：38 个源文件无错误。
- `git diff --check`：通过；Git 对若干现有 CRLF/LF 文件给出行尾转换提示，不是 whitespace error。
- PostgreSQL 专用并发测试：未执行；无 PostgreSQL 连接、迁移或数据库写入。

新增测试覆盖 requester 缺失/不存在/跨租户/禁用/软删除、首次和重复创建、hash 冲突、跨租户隔离、requester 隐私、ticket 租户与 hash 校验、租户范围读取与迁移、合法/非法状态、审批状态阻断、终态、attempt/version、stale version、业务异常回滚、提交失败回滚、精确幂等冲突识别和非目标 IntegrityError 透传。

## PostgreSQL 测试安全边界

静态检查 `backend/tests/test_tool_execution_postgres.py`：测试会在目标数据库中插入并删除记录。当前保护要求 localhost、数据库名 `_test` 后缀和既有表/约束；这些条件不足以单独证明目标库可丢弃。本阶段没有运行该测试，也未修改它。后续真实 PostgreSQL 验收前必须加入显式写入授权 gate（例如独立环境变量确认值 + 数据库名 allowlist/一次性专用数据库），并通过人工核对目标数据库身份后方可运行。

## 未完成能力与证据边界

- 未实现正式认证、JWT、RBAC、公开 Workflow API、Ticket Service 或 Approval Service。
- 未实现 LangGraph、模型调用、工具执行闭环、checkpoint 恢复、审批恢复、自动重试、MCP、RAG、Eval 或 Agent Trace。
- PostgreSQL migration、pgvector、复合约束和并发行为均未实连验证。
- 数据库模型和 Service 已实现不等于生产级多租户安全。

## 岗位价值与简历表述

可基于本阶段代码和测试表述：

> 基于 SQLAlchemy 2 实现租户范围的 WorkflowExecution 生命周期服务，支持开发环境可信 requester 校验、基于 canonical JSON/SHA-256 的幂等创建、显式状态迁移与版本 CAS；通过 SQLite 测试验证跨租户隔离、重复请求处理、状态机和事务回滚。

不得表述为 LangGraph Agent 已实现、PostgreSQL 并发已验证、生产多租户认证已完成、审批恢复已完成或外部工具 exactly-once。

## 下一阶段建议

停止扩张底层框架，进入“员工无法访问企业内部软件”的单 Agent 服务台纵向切片：结构化意图适配器（测试用 Fake LLM）、只读知识查询、证据不足时澄清/创建工单、权限变更风险审批、模拟授权工具、ToolExecution 账本、WorkflowExecution 状态和可追踪结果。该阶段再引入 LangGraph 与模型适配器，明确其 state/checkpoint 和数据库业务事实的边界，并通过 Fake LLM/Fake Tool 回归测试证明完整闭环。

## Git 与环境

- 未 commit、未 push。
- 未启动 Docker、WSL、PostgreSQL；未建立数据库连接或执行迁移。
- 保留历史基线和既有未提交工作。本报告不能代替提交前审查。

## P1 写入边界整改（2026-11-20）

独立审查发现 Repository 直接写入可绕过 Service 的 requester/ticket 校验和状态迁移规则。本次只修复该边界，不扩展 2D，也没有修改数据库模型或迁移。

- `WorkflowExecutionRepository.create()` 现在在自身写入路径中验证 requester 的 ID、tenant、`ACTIVE` 状态和未软删除状态；可选 ticket 必须存在、属于当前 tenant 且未软删除。查询使用 `FOR UPDATE`，在支持行锁的数据库中让关联校验与插入处于同一 Service 事务期间；SQLite 忽略行锁，因此 SQLite 测试不能证明并发软删除竞态已被 PostgreSQL 验证。
- Service 在处理幂等重放前调用相同的 Repository 关联校验方法；新建时 `create()` 再次执行该校验，确保 Repository 自身仍是受保护的写入边界。两次检查处于同一事务；支持行锁的数据库会在事务结束前持有锁。
- 新增 `backend/app/domain/workflow_lifecycle.py`，集中保存不可变的允许迁移映射、迁移校验和 attempt 递增规则，并承载 Repository 与 Service 共用的 workflow 领域异常。Service 和 Repository 均调用同一规则；Repository 在 SQL UPDATE 前拒绝非法迁移，并自行决定 attempt 是否递增，不接受调用者传入的 `increment_attempt`。
- 原有租户、expected version、expected state 条件和 SQL 原子 version + 1 保持不变；CAS 未命中仍由 Service 映射为并发更新冲突。非法迁移不会发出 UPDATE。
- `backend/tests/test_workflow_execution_repository.py` 中直接调用 Repository 的测试覆盖 requester/ticket 有效性、失败无残留及 Session 可复用、全部允许/拒绝迁移、tenant/version/state CAS、version 与 attempt 变化。

本次最终非 PostgreSQL 测试集为 **157 passed, 2 warnings**；`ruff check .` 通过；`ruff format --check .` 为 86 个文件已格式化；`mypy backend/app` 为 39 个源文件无错误；`git diff --check` 通过（Git 对原有 LF/CRLF 文件给出转换提示）。PostgreSQL、Docker、WSL 和数据库连接均未运行；没有执行 migration。SQLite 结果不构成 PostgreSQL 行锁或并发验证。

本次没有增加 Agent、LangGraph、审批执行、正式认证或生产级多租户能力。既有简历证据边界不变；这项整改属于对 Repository 写入不变量的加固，不作为独立项目成果。
