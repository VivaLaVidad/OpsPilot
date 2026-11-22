# OpsPilot Stage 3B — Milestone 2D.4 交付报告
# Workflow Recovery, Controlled Reconciliation & Execution Trace

**交付时间**：2026-11-21  
**工作区**：`D:\Workspace\OpsPilot`  
**Git 分支**：`feature/stage-3b-infrastructure`  
**HEAD**：`a724040c7623e35dfaf8e0276a29fd55f929c2f5`  
**测试状态**：**307 passed, 17 skipped, 1 warning in 14.37s**（相比 2D.3 基线 282 passed 净增 25 项全通自动化测试）

---

## 一、阶段定位与交付目标完成情况

本阶段的核心工程目标是：**补齐 OpsPilot 从“发现未知状态安全停车（Fail-Closed）”到“卡死检测 → 人工/受控对账恢复 → 全链路轨迹回放 → 可运维排障”的生产级工程闭环**。

### 核心任务与独立审计缺陷修复落地情况

1. **Task 1：LLM Adapter 连接池抖动治理（Pool Churn 修复）与严格 Fail-Closed**：
   - 根因定位：旧实现中每个 HTTP 请求均构建一次独立的 `OpenAICompatibleLLMAdapter` 并在请求退出时调用 `aclose()`，引发频繁的 TCP 握手与连接池释放（Pool Churn）；
   - 治理方案：在 `backend/app/main.py` 的 FastAPI `lifespan` 中初始化应用级适配器单例挂载至 `app.state.llm_adapter`，应用关机时集中执行 `await aclose()`；若配置了 `openai_compatible` 但未配置 API Key，启动期直接抛出 `RuntimeError` 拒绝服务，**严禁静默回退到 fake 模式**；
   - 依赖注入改造：`backend/app/agent/factory.py` 的 `build_service_desk_agent` 支持复用注入的 `llm_adapter`；`backend/app/api/dependencies/service_desk.py` 优先从 `request.app.state.llm_adapter` 获取单例，请求退出时**不调用**共享适配器的 `aclose()`；仅在单测无生命周期的场景下做局部回退构建与退出 cleanup；
   - 交付测试：`test_app_lifespan_llm_adapter_singleton_and_cleanup` 与 `test_get_service_desk_agent_dependency_lifecycle` 验证了单例复用、请求不关池、关机单次释放。

2. **Task 2：租户隔离审计日志仓储与受控对账领域服务（深度幂等与校验加固）**：
   - 审计仓储（`AuditLogRepository`，`backend/app/repositories/audit_log.py`）：
     - 复用现有 `audit_logs` 表及其 ORM 级不可篡改事件监听器（`before_update` / `before_delete` 抛错拦截）；
     - 支持 `append(...)` / `create(...)` 单事务写入，以及 `list_by_resource`、`list_by_request`、`list_by_tenant` 租户严格隔离查询。
   - 审计参数强校验与深度幂等（`ServiceDeskReconciliationService`，`backend/app/services/service_desk_reconciliation.py`）：
     - 单一数据库短事务内原子收口处于 `NEEDS_RECONCILIATION` 的请求与挂起的 `ToolExecution`；
     - **绝对禁止自动重试 `STARTED` 状态工具**，避免不可逆副作用；
     - **Pydantic 模式后校验**：在 `ServiceDeskReconcileRequestBody` 增加 `@model_validator(mode="after")`，当 `resolution == "CONFIRM_TOOL_SUCCEEDED"` 且 `tool_result is None` 时直接抛出 `ValueError`，FastAPI 严格返回 HTTP 422；
     - **深度幂等与冲突比对**：对已终态请求核对 `request.outcome`、`tool.status`、`software_identifier`、`availability`、`error_code`，决议一致幂等返回既有收据，冲突抛出 `ReconciliationConflict`（HTTP 409）；
     - **真实关联链路追踪**：从上下文透传真实 HTTP `request_id` 写入 `AuditLog.request_id`，杜绝将 request_id 错误记为资源实体 ID。

3. **Task 3：卡死/超时工作流检测与受控升级服务（`WorkflowRecoveryService`）**：
   - 文件：`backend/app/services/workflow_recovery.py`；
   - **扫描范围防误伤**：严格限定仅扫描状态为 `WorkflowExecutionStatus.RUNNING` 的执行（排除 `QUEUED` 等待中的正常请求），结合 `WorkflowExecution.updated_at <= cutoff`、`lease_until <= now`、`ToolExecution.started_at <= cutoff` 精准判定卡死；
   - **纯净 CAS 乐观锁事务回滚**：CAS 冲突时不调用外层已受控事务的 `session.rollback()`，通过专用分支安全跳过并记录告警，递增版本号；
   - **绝不发起盲目自动重试**，杜绝脑裂与重复调用；
   - 记录 `AuditLog` 结构化审计日志（`action="workflow.stale_escalated"`，透传真实 correlation ID）；
   - 支持时钟外部注入（Clock Injection），确保单测无 sleep、纯确定性执行。

4. **Task 4：HTTP 链路关联、对账端点与全链路轨迹回放（Trace）**：
   - `X-Request-ID` 安全治理：
     - 在 `RequestContextMiddleware` 中验证客户端传入的 `X-Request-ID`，符合 `^[A-Za-z0-9_.-]{1,64}$` 时采纳，超长（>64）或非法字符则安全替换为服务端生成的合规 UUID4；在响应头与结构化日志中统一透传；
   - 受控对账端点（`POST /api/v1/service-desk/requests/{request_id}/reconcile`）：
     - 使用严格 Pydantic 契约校验请求体（`extra="forbid"`），支持两类 resolution 及 `create_ticket` 开关；
     - 未决中（`PROCESSING`）请求拒绝并返回 409（`RECONCILIATION_NOT_REQUIRED`），跨租户 404，冲突 409；
   - 轨迹回放端点（`GET /api/v1/service-desk/requests/{request_id}/trace`）：
     - 精准按资源维度提取 `AuditLog`（`resource_type="service_desk_request", resource_id=request.id`），聚合返回请求快照（带文本安全截断）、工作流版本与状态、全部 `ToolExecution` 账本明细、关联工单与按时间正序排列的全部 `AuditLog` 审计事件；
     - 租户严格隔离，全程脱敏不泄露密钥或 Prompt 原文。

5. **Task 5：端到端场景演练（Scenario F）、测试套件与排障 Runbook**：
   - 自动化测试套件：`backend/tests/test_reconciliation_and_recovery.py`（22 项测试全通）；
   - E2E 演示扩展：在 `backend/tests/test_service_desk_e2e_demo.py` 中新增 `test_scenario_f_stalled_execution_reconciliation_and_trace`，完整跑通 `STARTED 卡死` → `Recovery 扫描升级 NEEDS_RECONCILIATION` → `Trace 轨迹回放` → `人工 Reconcile 受控收口` → `Trace 再次回放验证状态更新与 AuditLog 留痕`（共 12 个端到端测试用例全通）；
   - 运维排障手册：交付 `docs/operations/SERVICE_DESK_RUNBOOK.md`，面向现场工程师（FDE）与运维值班，详述环境变量检查、错误码速查、Trace 分析与对账 SOP。

6. **Task 6：本地交互式演示脚本安全加固与外键约束**：
   - 脚本路径：`scripts/run_local_demo.py`；
   - 默认数据库路径重定向至系统临时目录（`tempfile.gettempdir() / "opspilot_demo.db"`），避免污染工程工作区；
   - 在 `backend/app/db/session.py` 中全局监听 SQLite 引擎 `connect` 事件并执行 `PRAGMA foreign_keys=ON`，确保 SQLite 本地开发与 PostgreSQL 外键约束行为严格一致；
   - 移除从 `openai_compatible` 到 `fake` 模式的静默回退，API Key 缺失时直接报错并退出码 1（Fail-Closed）；
   - 配套单测：`backend/tests/test_local_demo_script.py`，验证种子初始化的一致性、严格幂等性与缺失密钥阻断保护。

7. **Task 7：零构建依赖「Agent 诊断与运维轨迹演示台」（`/demo` 控制台交付）**：
   - 访问入口：`GET /demo`（静态单页应用，零 Node.js/Webpack 打包依赖，纯原生 HTML5/CSS3/Vanilla JS，采用企业级深色运维风格）；
   - 接口支持：
     - `GET /api/v1/service-desk/runtime-info`：安全展示环境、模型、响应模式与数据库方言，绝不泄露 API Key；
     - `GET /api/v1/service-desk/requests?limit=20`：多租户隔离查询最近 20 条服务台请求，带状态指示彩标与 5 秒实时轮询；
     - `POST /api/v1/service-desk/demo/simulate-stalled`：非生产辅助注入端点，模拟工具 STARTED 卡死，在 `app_env="production"` 下严格返回 `403 Forbidden`；
   - 界面功能：
     - **顶部状态栏**：实时渲染 Agent 运行时及工具可用状态；
     - **左侧场景触发**：支持手动录入与 5 大预置场景一键发起（CRM 正常诊断、Figma 澄清、权限工单流转、大模型故障、卡死注入与恢复）；
     - **中部请求列表**：支持查看不同状态请求与点击溯源；
     - **右侧轨迹与对账面板**：点击请求即刻渲染完整 Execution Trace 时间线；当请求处于 `NEEDS_RECONCILIATION` 时动态展开受控对账表单，支持在线选择 `CONFIRM_TOOL_SUCCEEDED` / `CONFIRM_TOOL_FAILED_AND_ESCALATE` 现场提交并刷新收据。

---

## 二、真实变更文件清单

| 文件路径 | 变更类型 | 说明 |
|---|---|---|
| `backend/app/main.py` | 修改 | `lifespan` 挂载应用级 `llm_adapter` 单例并在关机时统一 `aclose()`；挂载 `/demo` 静态路由 |
| `backend/app/db/session.py` | 修改 | SQLite 引擎全局注册 `connect` 监听并强制启用 `PRAGMA foreign_keys=ON` |
| `backend/app/agent/factory.py` | 修改 | `build_service_desk_agent` 支持复用注入的 `llm_adapter` |
| `backend/app/api/dependencies/service_desk.py` | 修改 | 优先复用 `app.state.llm_adapter` 单例，避免请求级 Pool Churn |
| `backend/app/core/middleware.py` | 修改 | `X-Request-ID` 支持 `^[A-Za-z0-9_.-]{1,64}$` 字符集与超长安全回退 |
| `backend/app/repositories/audit_log.py` | 新增 | 租户隔离、Append-only 审计日志仓储，提供 `append = create` 别名 |
| `backend/app/services/service_desk_reconciliation.py` | 新增 | 单事务受控对账服务，支持 `create_ticket: bool` 开关、深度幂等与冲突核验 |
| `backend/app/services/workflow_recovery.py` | 新增 | 卡死/滞留检测与 CAS 升级服务（仅扫描 RUNNING 状态，时钟注入、禁止盲目重试） |
| `backend/app/services/service_desk_trace.py` | 新增 | 全链路 Trace 聚合服务（基于 resource 精准过滤 AuditLog） |
| `backend/app/api/schemas/service_desk.py` | 修改 | 新增对账请求体（含 `@model_validator` 校验）、Trace 响应、请求列表与 RuntimeInfo 模型 |
| `backend/app/api/v1/service_desk.py` | 修改 | 挂载对账、Trace、`GET /requests`、`GET /runtime-info`、`POST /demo/simulate-stalled` |
| `backend/app/domain/workflow_lifecycle.py` | 修改 | 扩展 `QUEUED -> FAILED`、`WAITING_USER -> FAILED` 等合法终态转移 |
| `backend/app/repositories/tool_execution.py` | 修改 | 新增 `list_by_execution` 与 `get_started_for_workflow_for_update` |
| `backend/app/repositories/service_desk_request.py` | 修改 | 新增 `list_recent`、`update_reconciled_result` 与 `mark_needs_reconciliation` |
| `backend/app/services/exceptions.py` | 修改 | 新增 `ReconciliationConflict` 与 `ReconciliationNotRequired` 异常 |
| `backend/app/core/exceptions.py` | 修改 | 注册异常处理器映射至 HTTP 409 |
| `backend/app/agent/tools/service_status.py` | 修改 | 适配 Pydantic JSON 请求体验证模式 |
| `backend/app/static/demo/index.html` | 新增 | 零构建依赖的企业暗色风格「Agent 诊断与运维轨迹演示台」单页应用 |
| `scripts/run_local_demo.py` | 新增 | 本地交互演示脚本与幂等种子初始化工具（加固 Fail-Closed 与临时路径保护） |
| `backend/tests/test_local_demo_script.py` | 新增 | 演示脚本种子初始化幂等性及缺失密钥 Fail-Closed 单元测试 |
| `backend/tests/test_reconciliation_and_recovery.py` | 新增 | 22 项 Recovery、对账、Trace、隔离、生命周期及 422 校验测试 |
| `backend/tests/test_service_desk_e2e_demo.py` | 修改 | 新增 Scenario F 全链路测试（共 12 个端到端测试用例） |
| `docs/operations/SERVICE_DESK_RUNBOOK.md` | 新增 | 实用 FDE 运维排障手册（补充 `/demo` 演示台说明） |
| `docs/STAGE_3B_MILESTONE_2D4_REPORT.md` | 新增 | 本交付报告 |

---

## 三、架构、模型与状态机变更事实

1. **零新增数据库迁移（No 0005 Migration）**：
   - 现有的 `0001`–`0004` Alembic 迁移脚本完整包含了 `audit_logs`、`workflow_executions`、`tool_executions`、`service_desk_requests`、`tickets` 的全部表结构与约束；
   - `ServiceDeskRequest.outcome` CHECK 约束原生支持 `'NEEDS_RECONCILIATION'`；`ck_service_desk_requests_completion_time_matches_outcome` 完美兼容未决态（`completed_at IS NULL`）与终态；
   - 完全复用现有 schema，未引入任何破坏性迁移或多余字段。
2. **状态机转换矩阵扩展（`workflow_lifecycle.py`）**：
   - 原转换矩阵中挂起与重试状态无法直接收口为失败终态；
   - 本阶段显式扩展：
     - `QUEUED: {RUNNING, CANCELLED, FAILED}`
     - `WAITING_USER: {RUNNING, CANCELLED, FAILED}`
     - `RETRYABLE: {RUNNING, CANCELLED, FAILED}`
   - 保证受控对账或异常升级流程均能通过 `validate_workflow_transition` 安全推进。

---

## 四、命令原始验证证据（100% 逐字对应）

### 1. 全量自动化测试（307 passed, 17 skipped, 0 failed）
**命令**：`uv run pytest backend/tests -p no:cacheprovider -q`
```
........................................................................ [ 22%]
...............................................sss...................... [ 44%]
.......ssssssssssss..................................................... [ 66%]
............................................ss.......................... [ 88%]
....................................                                     [100%]
============================== warnings summary ===============================
backend/tests/test_business_models.py::test_alembic_autogenerate_sees_models_and_revision_chain
  D:\Workspace\OpsPilot\.venv\Lib\site-packages\alembic\config.py:604: DeprecationWarning: No path_separator found in configuration; falling back to legacy splitting on spaces, commas, and colons for prepend_sys_path.  Consider adding path_separator=os to Alembic config.
    util.warn_deprecated(

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ===========================
SKIPPED [3] backend\tests\test_llm_live_smoke.py:64: OPSPILOT_ENABLE_LLM_LIVE_TEST is not enabled; skipping live LLM provider smoke test
SKIPPED [1] backend\tests\test_postgres_integration.py:152: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_postgres_integration.py:160: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_postgres_integration.py:224: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_postgres_integration.py:267: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_postgres_integration.py:282: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_postgres_integration.py:325: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_postgres_integration.py:368: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_postgres_integration.py:413: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_postgres_integration.py:456: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_postgres_integration.py:507: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_postgres_integration.py:558: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_postgres_integration.py:623: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_tool_execution_postgres.py:114: OPSPILOT_TEST_POSTGRES_URL is not configured
SKIPPED [1] backend\tests\test_tool_execution_postgres.py:149: OPSPILOT_TEST_POSTGRES_URL is not configured
307 passed, 17 skipped, 1 warning in 14.37s
```

### 2. 专项对账、本地脚本与 E2E Demo 测试（36 passed）
**命令**：`uv run pytest backend/tests/test_reconciliation_and_recovery.py backend/tests/test_local_demo_script.py backend/tests/test_service_desk_e2e_demo.py -v -p no:cacheprovider`
```
============================= test session starts =============================
platform win32 -- Python 3.12.7, pytest-8.4.2, pluggy-1.7.0 -- D:\Workspace\OpsPilot\.venv\Scripts\python.exe
rootdir: D:\Workspace\OpsPilot
configfile: pyproject.toml
plugins: anyio-4.16.0, langsmith-0.16.0, cov-6.3.0
collecting ... collected 36 items

backend/tests/test_reconciliation_and_recovery.py::test_recovery_detects_and_escalates_stale_executions PASSED [  2%]
backend/tests/test_reconciliation_and_recovery.py::test_recovery_skips_terminal_executions PASSED [  5%]
backend/tests/test_reconciliation_and_recovery.py::test_reconciliation_confirm_tool_succeeded_available PASSED [  8%]
backend/tests/test_reconciliation_and_recovery.py::test_reconciliation_confirm_tool_succeeded_outage_creates_ticket PASSED [ 11%]
backend/tests/test_reconciliation_and_recovery.py::test_reconciliation_confirm_tool_failed_and_escalate PASSED [ 13%]
backend/tests/test_reconciliation_and_recovery.py::test_reconciliation_idempotency_and_conflict_handling PASSED [ 16%]
backend/tests/test_reconciliation_and_recovery.py::test_reconciliation_rejects_unneeded_reconciliation_on_processing PASSED [ 19%]
backend/tests/test_reconciliation_and_recovery.py::test_http_reconcile_and_trace_endpoints PASSED [ 22%]
backend/tests/test_reconciliation_and_recovery.py::test_cross_tenant_isolation_on_reconcile_and_trace PASSED [ 25%]
backend/tests/test_reconciliation_and_recovery.py::test_get_service_desk_agent_dependency_lifecycle PASSED [ 27%]
backend/tests/test_reconciliation_and_recovery.py::test_app_lifespan_llm_adapter_singleton_and_cleanup PASSED [ 30%]
backend/tests/test_reconciliation_and_recovery.py::test_reconcile_confirm_tool_failed_without_ticket PASSED [ 33%]
backend/tests/test_reconciliation_and_recovery.py::test_request_id_middleware_charset_and_length PASSED [ 36%]
backend/tests/test_reconciliation_and_recovery.py::test_audit_log_repository_append_alias PASSED [ 38%]
backend/tests/test_reconciliation_and_recovery.py::test_reconcile_confirm_tool_succeeded_missing_tool_result_returns_422 PASSED [ 41%]
backend/tests/test_reconciliation_and_recovery.py::test_reconcile_duplicate_conflict_handling PASSED [ 44%]
backend/tests/test_reconciliation_and_recovery.py::test_recovery_does_not_escalate_queued_workflows PASSED [ 47%]
backend/tests/test_reconciliation_and_recovery.py::test_audit_log_stores_real_x_request_id_and_trace_reflects_it PASSED [ 50%]
backend/tests/test_reconciliation_and_recovery.py::test_list_recent_requests_and_cross_tenant_isolation PASSED [ 52%]
backend/tests/test_reconciliation_and_recovery.py::test_runtime_info_endpoint_sanitizes_secrets PASSED [ 55%]
backend/tests/test_reconciliation_and_recovery.py::test_demo_console_static_endpoint PASSED [ 58%]
backend/tests/test_reconciliation_and_recovery.py::test_demo_simulate_stalled_and_production_protection PASSED [ 61%]
backend/tests/test_local_demo_script.py::test_seed_demo_environment_idempotent PASSED [ 63%]
backend/tests/test_local_demo_script.py::test_run_local_demo_missing_key_fails_closed PASSED [ 66%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_a_normal_diagnostic_issue PASSED [ 69%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_b_ambiguous_query_requires_clarification PASSED [ 72%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_c_permission_escalation_triggers_ticket PASSED [ 75%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_d_model_exceptions_fail_closed[HTTP_429_RateLimit-<lambda>] PASSED [ 77%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_d_model_exceptions_fail_closed[HTTP_500_ServerError-<lambda>] PASSED [ 80%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_d_model_exceptions_fail_closed[HTTP_402_InsufficientBalance-<lambda>] PASSED [ 83%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_d_model_exceptions_fail_closed[ReadTimeout-<lambda>] PASSED [ 86%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_d_model_exceptions_fail_closed[EmptyChoices-<lambda>] PASSED [ 88%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_d_model_exceptions_fail_closed[InvalidJSON-<lambda>] PASSED [ 91%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_d_model_exceptions_fail_closed[UnknownExtraFields-<lambda>] PASSED [ 94%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_e_idempotent_replay_and_conflict_rejection PASSED [ 97%]
backend/tests/test_service_desk_e2e_demo.py::test_scenario_f_stalled_execution_reconciliation_and_trace PASSED [100%]

============================= 36 passed in 7.00s ==============================
```
```

### 3. 代码规范检查
**命令**：`uv run ruff check backend/ scripts/`
```
All checks passed!
```

### 4. 代码格式检查
**命令**：`uv run ruff format --check backend/ scripts/`
```
94 files already formatted
```

### 5. 类型安全检查
**命令**：`uv run mypy backend/app/`
```
Success: no issues found in 62 source files
```

### 6. 包依赖锁检查
**命令**：`uv run uv lock --check`
```
Resolved 76 packages in 1ms
```

### 7. Alembic 离线静态 SQL 校验
**命令**：`uv run alembic upgrade head --sql` / `downgrade head:base --sql`
```
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Generating static SQL
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running upgrade  -> 0001_enable_vector, Enable pgvector extension; no business tables are created in Stage 3B M1.
INFO  [alembic.runtime.migration] Running upgrade 0001_enable_vector -> 0002_core_business_models, Create OpsPilot core business tables after enabling pgvector.
INFO  [alembic.runtime.migration] Running upgrade 0002_core_business_models -> 0003_service_desk_request, Create tenant-safe persisted service desk intake requests.
INFO  [alembic.runtime.migration] Running upgrade 0003_service_desk_request -> 0004_service_desk_outcomes_and_ticket_scope, Persist service-desk outcomes and enforce tenant-scoped ticket links.
[Exit Code: 0]
```

### 8. Git 状态核验（红线确认：暂存区 100% 干净，无 git add）
**命令**：`git --no-pager diff --check`
```
[Exit Code: 0]（无任何空白冲突或标记）
```
**命令**：`git --no-pager diff --cached`
```
[Exit Code: 0]（输出为空，暂存区绝对干净）
```
**命令**：`git status --short`
```
 M .env.example
 M README.md
 M backend/app/api/v1/health.py
 M backend/app/api/v1/router.py
 M backend/app/core/config.py
 M backend/app/core/exceptions.py
 M backend/app/core/middleware.py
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
?? backend/app/repositories/audit_log.py
?? backend/app/repositories/service_desk_request.py
?? backend/app/repositories/ticket.py
?? backend/app/repositories/tool_execution.py
?? backend/app/repositories/workflow_execution.py
?? backend/app/security/
?? backend/app/services/exceptions.py
?? backend/app/services/service_desk_intake.py
?? backend/app/services/service_desk_reconciliation.py
?? backend/app/services/service_desk_result.py
?? backend/app/services/service_desk_trace.py
?? backend/app/services/ticket_fallback.py
?? backend/app/services/tool_execution.py
?? backend/app/services/workflow_execution.py
?? backend/app/services/workflow_recovery.py
?? backend/app/static/
?? backend/migrations/versions/0002_core_business_models.py
?? backend/migrations/versions/0003_service_desk_request.py
?? backend/migrations/versions/0004_service_desk_outcomes_and_ticket_scope.py
?? backend/tests/evaluation/
?? backend/tests/test_agent_understanding.py
?? backend/tests/test_agent_workflow.py
?? backend/tests/test_business_models.py
?? backend/tests/test_llm_live_smoke.py
?? backend/tests/test_local_demo_script.py
?? backend/tests/test_openai_compatible_adapter.py
?? backend/tests/test_postgres_integration.py
?? backend/tests/test_reconciliation_and_recovery.py
?? backend/tests/test_service_desk_api.py
?? backend/tests/test_service_desk_e2e_demo.py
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
?? docs/STAGE_3B_MILESTONE_2D2_REPORT.md
?? docs/STAGE_3B_MILESTONE_2D3_REPORT.md
?? docs/STAGE_3B_MILESTONE_2D4_REPORT.md
?? docs/evaluation/
?? docs/handover/
?? docs/knowledge/
?? docs/operations/
?? docs/superpowers/
?? scripts/
```

---

## 五、明确未验证边界与工程真实性承诺

1. **真实 PostgreSQL 物理连接未启动**：
   - 依据红线要求，未启动 Docker Desktop / WSL / 本地 PostgreSQL 服务；14 项 PostgreSQL 集成测试保持通过环境变量跳过（`SKIPPED: OPSPILOT_TEST_POSTGRES_URL is not configured`），离线静态 SQL 已验证兼容。
2. **真实大模型在线 Live Smoke 测试保持可选**：
   - 本阶段全量测试默认使用确定性 Fake/Mock 适配器，3 项真实供应商 Live Smoke 测试按设计跳过（`SKIPPED: OPSPILOT_ENABLE_LLM_LIVE_TEST is not enabled`）。
3. **无后台常驻 Worker / 消息队列**：
   - 本阶段未引入 Redis、Celery、Kafka 或常驻守护线程；卡死检测由 `WorkflowRecoveryService` 封装为服务级方法，可供定时 Job、运维脚本或管理接口调用。
4. **认证体系保持开发环境 Resolver**：
   - 身份与租户解析当前依赖 `resolve_development_tenant`；正式的生产级 JWT / RBAC 鉴权体系尚未实现。

---

## 六、求职简历表述与面试问答线索

### 1. 推荐写入简历的条款
> **智能运维 Agent 工作流韧性与故障恢复治理（OpsPilot）**：
> - 针对生产环境下 Agent 工具调用失联或崩溃风险，设计并落地 **ToolExecution 状态账本与 CAS 乐观锁防脑裂控制**；定义 `STARTED` 状态安全红线，严禁盲目自动重试，规避重复副作用。
> - 实现滞留执行扫描升级服务（`WorkflowRecoveryService`）与受控对账单事务服务（`ServiceDeskReconciliationService`），在未知异常下安全停车（Fail-Closed 置为 `NEEDS_RECONCILIATION`），支持人机协作决策收口（`CONFIRM_TOOL_SUCCEEDED` / `CONFIRM_TOOL_FAILED_AND_ESCALATE`）与幂等降级建单。
> - 打造全链路执行轨迹回放体系（`GET /trace`）与基于 `AuditLog` 的不可篡改审计链路；治理 FastAPI Lifespan 应用级连接池，彻底消除大模型适配器请求级 Pool Churn 抖动。

### 2. 高频面试追问与标准回答
- **Q1：为什么工具状态处于 `STARTED` 时坚决不自动重试，而要转入 `NEEDS_RECONCILIATION`？**
  - **回答**：在分布式或多系统集成中，`STARTED` 意味着出站请求已发送，但未收到或未持久化响应。此时网络超时可能只是回包丢失，外部系统（如创建账号、执行变更、充值调用）实际上可能已经执行成功。若 Agent 自动重发请求，会引发重复计费、重复建单或数据覆盖。OpsPilot 选择“先安全停车，记录不可篡改审计账本，再通过受控对账由人工或外部对账结果原子收口”，这是金融级与严肃企业级系统的高可用铁律。
- **Q2：在高并发下，如何保证多位运维人员或自动化脚本对同一个卡死请求对账时不发生竞争覆盖？**
  - **回答**：通过数据库短事务结合 CAS（Compare-And-Swap）乐观锁机制。更新时检查 `WorkflowExecution.version` 与既有状态，只有版本号匹配才递增更新；若并发请求先完成，后续请求会检测到当前状态已非 `NEEDS_RECONCILIATION`：若决议内容与既有终态一致，则幂等返回既有收据；若决议内容冲突，则抛出 `ReconciliationConflict`（HTTP 409），严格杜绝并发脏写。
- **Q3：FastAPI 中如何避免 LLM HTTP Client 请求级连接池抖动（Pool Churn）？**
  - **回答**：旧实现中将 Client 的创建和 `aclose()` 写在请求级 Depends 中，导致每次 HTTP 请求都建立握手并在请求结束时关闭连接池。改进方案是将 `OpenAICompatibleLLMAdapter` 提升至 FastAPI `lifespan` 应用级单例生命周期，挂载至 `app.state.llm_adapter`，供各请求只读复用连接池；请求退出时不关闭共享 Client，待整个 Web 进程优雅停机（Shutdown）时再统一调用 `aclose()` 释放资源。
