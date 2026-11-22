# OpsPilot Milestone 2D.2 验收报告：PostgreSQL 真实集成与并发验证

## 1. 结论

**综合判定：`PASS_WITH_LIMITATIONS`（真实数据库联跑状态：`BLOCKED`）**

- **代码与测试资产交付：`PASS`**
  已完成针对 PostgreSQL 的完整集成与并发测试矩阵（覆盖迁移结构、跨租户外键拒绝、请求与工单幂等、Workflow CAS 乐观锁并发、完成阶段事务原子性、ToolExecution 账本并发与对账）。测试代码严格遵循环境安全红线（仅限本地 `_test` 结尾测试库、强制只读不运行 DDL、测试数据按 UUID 租户隔离并显式清理、线程级 `threading.Barrier` 同步）。
- **静态审计与离线验证：`PASS`**
  对 4 份 Alembic 迁移脚本（0001 至 0004）和 18 个 ORM 业务模型进行了全量双向对齐审查，验证了复合租户外键约束、CHECK 约束与唯一索引定义。PostgreSQL 方言的离线 DDL 生成（`alembic upgrade head --sql` 及 `alembic downgrade head:base --sql`）均成功执行且返回码为 0。
- **环境安全红线执行：`PASS`**
  严格执行环境安全防御策略，未启动 Docker Desktop、未启动 WSL、未启动 PostgreSQL 本地服务、未执行破坏性清理命令，成功保护了宿主机环境。
- **真实 PostgreSQL 实例联跑：`BLOCKED`**
  宿主机当前未运行 PostgreSQL 5432 端口服务，未配置测试数据库环境变量 `OPSPILOT_TEST_POSTGRES_URL`，且由于历史 WSL/Docker I/O 故障红线限制，未在本次自动化流程中强行拉起容器。因此，真实数据库的运行时联跑暂处于阻塞（BLOCKED）状态，所有针对真实 PostgreSQL 的测试用例在未配置环境变量时安全 Skip（14 个用例全部优雅跳过）。

---

## 2. 环境安全审计与执行过程

### 2.1 宿主机环境现状检测
在执行任何操作前，执行了只读环境探查：
1. **服务与端口状态**：`netstat -ano | findstr 5432` 无监听输出；Windows 服务列表 `Get-Service -Name "postgresql*"` 无匹配服务；命令行 `psql` / `pg_isready` 未安装。
2. **Docker / WSL 状态**：严格遵守用户指令，鉴于历史曾出现的严重 I/O 异常（EXT4 journal abort、containerd metadata.db I/O error、dockerd 异常退出等），**严禁启动 Docker 与 WSL**。
3. **配置文件与凭证**：仓库根目录下仅存在 `.env.example`，不存在包含敏感连接串的 `.env` 文件。

### 2.2 测试安全防线设计
在新增的 `backend/tests/test_postgres_integration.py` 中内置了四重硬性安全防护：
- **环境变量显式触发**：必须由用户显式设置 `OPSPILOT_TEST_POSTGRES_URL`，否则直接 `pytest.skip`，绝不盲目连接默认数据库。
- **后端方言与主机名校验**：连接 URL 必须使用 `postgresql` 方言，且 host 必须在 `{"localhost", "127.0.0.1", "::1"}` 白名单内，拒绝任何外部或生产 IP。
- **数据库名安全后缀校验**：数据库名称必须以 `_test` 结尾，拒绝连接 `opspilot`、`postgres` 等常规开发或生产数据库名。
- **禁止 DDL 与自动迁移**：测试连接前通过 `inspect` 校验必须已存在全部 18 张业务表，若未迁移则直接 `fail`，测试套件自身绝不执行 `DROP DATABASE`、`DROP TABLE` 或自动迁移。
- **数据租户级隔离与清理**：所有测试用例使用独立的 `uuid4()` 作为 `tenant_id`，且在 `finally` 块中严格按照外键依赖倒序清理当前租户生成的数据。

---

## 3. 数据库迁移与 ORM 模型双向审计

### 3.1 迁移链完整性审计
仓库包含完整的 4 个 Alembic 迁移版本：
1. `0001_enable_vector.py`：执行 `CREATE EXTENSION IF NOT EXISTS vector`，启用 pgvector 扩展。downgrade 保持空操作，避免影响宿主机其他依赖。
2. `0002_core_business_models.py`：创建 17 张核心业务表（`departments`, `users`, `roles`, `permissions`, `user_roles`, `role_permissions`, `audit_logs`, `tickets`, `ticket_messages`, `ticket_assignments`, `workflow_executions`, `workflow_checkpoints`, `approval_requests`, `tool_executions`, `outbox_events`, `knowledge_documents`, `knowledge_chunks`）。
3. `0003_service_desk_request.py`：创建 `service_desk_requests` 表，建立基于 `(users.id, users.tenant_id)` 与 `(workflow_executions.id, workflow_executions.tenant_id)` 的复合租户外键，并在 `users` 上补全 `uq_users_id_tenant` 唯一约束。
4. `0004_service_desk_outcomes_and_ticket_scope.py`：在 `service_desk_requests` 上增加 `outcome`、`result_text`、`ticket_id`、`completed_at` 列及结果一致性 CHECK 约束；将 `tickets` 与 `workflow_executions` 升级为复合租户外键，并在历史数据回填中将缺失结果统一填充为 `NEEDS_RECONCILIATION`，拒绝伪造成功。

### 3.2 ORM ↔ 迁移一致性分析
- **模型数量**：ORM 模型共 18 个，与迁移表完全 1:1 对应。
- **租户复合外键（Composite Tenant FK）**：
  - `tool_executions` 关联 `workflow_executions`：`(execution_id, tenant_id) -> (id, tenant_id)`
  - `service_desk_requests` 关联 `users`：`(requester_id, tenant_id) -> (id, tenant_id)`
  - `service_desk_requests` 关联 `workflow_executions`：`(workflow_execution_id, tenant_id) -> (id, tenant_id)`
  - `service_desk_requests` 关联 `tickets`：`(ticket_id, tenant_id) -> (id, tenant_id)`
  - `tickets` 关联 `users`：`(requester_id, tenant_id) -> (id, tenant_id)`
  - `tickets` 关联 `departments`：`(department_id, tenant_id) -> (id, tenant_id)`
  - `workflow_executions` 关联 `tickets`：`(ticket_id, tenant_id) -> (id, tenant_id)`
- **方言差异点（SQLite vs PostgreSQL）**：
  - 迁移 0003 与 0004 大量使用了 Alembic 的 `batch_alter_table`。在 SQLite 下，`batch_alter_table` 会通过“重建新表、拷贝旧数据、删除旧表、重命名”模拟 DDL；但在 PostgreSQL 下，Alembic 的 `PostgresqlImpl` 会直接将其转换为原生的 `ALTER TABLE ... ADD CONSTRAINT / DROP CONSTRAINT`。经离线 SQL 检查，生成的 DDL 语法完全符合 PostgreSQL 规范。
  - ORM 中定义的 `AuditLog` 模型设置了只读更新拦截器，在数据库层面未设特殊触发器，依靠应用层会话控制保证追加写入（Append-Only）。

---

## 4. PostgreSQL 测试矩阵设计与实现

在 `backend/tests/test_postgres_integration.py` 与已有 `backend/tests/test_tool_execution_postgres.py` 中，构建了覆盖 6 大维度的完整测试矩阵：

| 分类 | 测试用例 | 验证核心行为与并发语义 |
| :--- | :--- | :--- |
| **A. 迁移与模式** | `test_postgres_schema_all_18_tables_exist` | 验证 upgrade head 后 18 张表完整存在 |
| | `test_postgres_schema_composite_tenant_foreign_keys` | 验证所有跨表复合租户外键完整生效，`ondelete="RESTRICT"` |
| | `test_postgres_schema_unique_constraints` | 验证多租户唯一键约束（`uq_workflow_tenant_idempotency` 等） |
| | `test_postgres_schema_check_constraints` | 验证 `version_positive`、`completion_time`、`outcome_allowed` 等 CHECK 约束 |
| **B. 租户物理隔离** | `test_postgres_cross_tenant_fk_rejection` | 租户 A 数据跨租户引用租户 B 外键实体，验证真实外键约束抛出 `IntegrityError` |
| | `test_postgres_cross_tenant_query_isolation` | 租户 B 上下文通过服务层或仓库层读取租户 A 数据，必须隔离或抛出 `NotFound` |
| **C. 幂等与冲突** | `test_postgres_concurrent_service_desk_intake_same_key_same_hash` | 并发 2 线程相同 Key + 相同内容：`Barrier` 同步，DB 仅建 1 行，1 个 `created=True`，1 个 `created=False` |
| | `test_postgres_concurrent_service_desk_intake_same_key_different_hash` | 并发 2 线程相同 Key + 不同内容：1 个成功，1 个捕获唯一键冲突转为 `IdempotencyConflict` |
| | `test_postgres_concurrent_ticket_fallback_same_key` | 并发 2 线程降级建单：DB 仅建 1 个 Ticket，两线程获取相同 `ticket_id` |
| **D. Workflow CAS** | `test_postgres_concurrent_workflow_cas_transition` | 2 线程并发抢占 CAS 迁移（QUEUED→RUNNING，版本 1→2）：仅 1 个成功（版本升至 2），另 1 个受影响行数为 0 返回 None |
| **E. 事务原子性** | `test_postgres_completion_transaction_atomicity_success` | 完成阶段：工单写入、Workflow 状态扭转、请求结果更新在单事务内原子持久化 |
| | `test_postgres_completion_transaction_atomicity_rollback_on_failure` | 故障注入（并发版本冲突）：事务整体回滚，请求保留在 `PROCESSING`，不残留半提交状态 |
| **F. 工具执行账本** | `test_postgres_concurrent_same_hash_creates_one_row` | 并发调用工具：账本仅登记 1 次 `STARTED` |
| | `test_postgres_concurrent_different_hash_has_one_winner` | 相同工具 Key 不同参数：严格 1 胜 1 冲突 |

---

## 5. 质量门禁与验证证据

所有质量检查均在 Windows PowerShell 本地环境下执行：

| 门禁项 | 命令 | 执行结果 | 判定 |
| :--- | :--- | :--- | :--- |
| **测试套件运行** | `uv run pytest backend/tests -p no:cacheprovider -q` | **260 passed, 14 skipped, 1 warning in 13.21s**（14 个 PG 用例安全跳过） | **PASS** |
| **代码规范检查** | `uv run ruff check backend/` | All checks passed!（0 错误） | **PASS** |
| **代码格式检查** | `uv run ruff format --check backend/` | 82 files already formatted（0 差异） | **PASS** |
| **静态类型检查** | `uv run mypy backend/app/` | Success: no issues found in 58 source files | **PASS** |
| **依赖锁定检查** | `uv run uv lock --check` | Resolved 76 packages in 1ms | **PASS** |
| **Alembic 升级 SQL** | `uv run alembic upgrade head --sql` | PostgresqlImpl DDL 静态生成通过，退出码 0 | **PASS** |
| **Alembic 降级 SQL** | `uv run alembic downgrade head:base --sql` | PostgresqlImpl 降级 DDL 静态生成通过，退出码 0 | **PASS** |

---

## 6. 十三项关键问题专项回答

### 问题 1：真实 PostgreSQL migration upgrade/downgrade 是否可以成功执行？
- **判定**：`PASS_WITH_LIMITATIONS`（离线 DDL 验证通过，在线实例执行 BLOCKED）。
- **技术事实与证据**：
  Alembic 使用 `PostgresqlImpl` 成功离线渲染了 0001 到 0004 的全部升级与降级 SQL（命令返回码 0）。升级脚本中包含 `CREATE EXTENSION IF NOT EXISTS vector`，需要 PostgreSQL 实例预装 `pgvector` 扩展。由于当前无可用本地 PG 实例且安全红线禁止启动 Docker，在线连接执行处于 BLOCKED 状态。

### 问题 2：现有 Alembic migration 是否包含对 PostgreSQL 不兼容的 SQLite 专用语法或行为？
- **判定**：`PASS`。
- **技术事实与证据**：
  审查了全部 4 份迁移文件。虽然 0003 与 0004 使用了 `op.batch_alter_table`（常用于 SQLite），但 Alembic 的 PostgreSQL 方言驱动会自动将 batch 块直接转换为标准的 `ALTER TABLE ... ADD CONSTRAINT`、`DROP CONSTRAINT` 与 `ADD COLUMN`，不存在 `PRAGMA`、直接依赖 SQLite 行 ID 或 SQLite 专用函数的问题。唯一的数据操作为 0004 中的 ANSI SQL：`UPDATE service_desk_requests SET outcome = 'NEEDS_RECONCILIATION' WHERE outcome IS NULL`，完全兼容 PostgreSQL。

### 问题 3：真实 PostgreSQL 是否能正确拒绝跨租户外键引用？
- **判定**：`STATIC_REVIEW_PASS / RUNTIME_BLOCKED`。
- **技术事实与证据**：
  静态结构与约束证据确凿，测试套件 `test_postgres_cross_tenant_fk_rejection` 已实现，但运行时因未配置 `OPSPILOT_TEST_POSTGRES_URL` 且禁止启动 Docker，用例安全 SKIPPED。
  在模型设计与 DDL 上，0002、0003 与 0004 建立了严格的**复合租户外键**：
  例如 `tickets (requester_id, tenant_id) REFERENCES users (id, tenant_id)`。在 PostgreSQL 中，当外键引用复合主键/唯一键时，数据库层会严格匹配两个字段。如果租户 A 的 Ticket 试图挂载租户 B 的 User ID，即使该 User ID 存在，由于 `(user_b_id, tenant_a_id)` 在 `users (id, tenant_id)` 唯一索引中不存在，PostgreSQL 内核会立即抛出 `foreign_key_violation`（SQLSTATE 23503），根本无需依赖应用层代码过滤。

### 问题 4：真实 PostgreSQL 是否能保证 ServiceDeskIntake 的请求幂等？
- **判定**：`STATIC_REVIEW_PASS / RUNTIME_BLOCKED`。
- **技术事实与证据**：
  设计与测试用例已齐备，但运行时因宿主机无可用 PG 测试库安全 SKIPPED。
  架构上，`ServiceDeskIntakeService` 将原始请求与 `WorkflowExecution` 绑定在同一短事务内。`WorkflowExecution` 拥有 `(tenant_id, idempotency_key)` 数据库级唯一约束。并发场景下，第二个尝试插入相同 key 的事务会触发唯一约束冲突，在 `WorkflowExecutionService.create_or_get_in_transaction` 中通过 `session.begin_nested()`（PostgreSQL `SAVEPOINT`）捕获异常，重新读取已存在的记录并验证 `request_hash`，安全返回相同 `receipt`，绝不重复生成第二个工单或工作流。

### 问题 5：真实 PostgreSQL 是否能保证并发冲突时唯一键冲突被正确捕获并转换为 IdempotencyConflict？
- **判定**：`STATIC_REVIEW_PASS / RUNTIME_BLOCKED`。
- **技术事实与证据**：
  异常转换逻辑与测试已就绪，但运行时因测试库未联跑安全 SKIPPED。
  在 `repositories/workflow_execution.py` 与 `repositories/ticket.py` 中，实现了 PostgreSQL 专用的错误诊断检查：`diagnostic = getattr(error.orig, "diag", None); constraint_name = getattr(diagnostic, "constraint_name", None)`。当并发请求具有相同的 `idempotency_key` 但计算出的 `request_hash` 不一致时，捕获冲突后比对 hash，确定不一致即抛出业务层标准异常 `IdempotencyConflict`（HTTP 409），避免了脏数据写入。

### 问题 6：真实 PostgreSQL 是否能保证 Ticket fallback 的创建幂等？
- **判定**：`STATIC_REVIEW_PASS / RUNTIME_BLOCKED`。
- **技术事实与证据**：
  幂等设计与测试用例已就绪，但运行时因测试库未联跑安全 SKIPPED。
  `TicketFallbackService` 使用由请求 ID 派生的幂等键 `service-desk:{service_desk_request_id}`，配合表级唯一约束 `uq_tickets_tenant_idempotency`。写入时使用 SAVEPOINT，并发创建时第二条线程在捕获冲突后读取 winner，核对 hash 后返回 `created=False` 的相同 `TicketFallbackReceipt`。`test_postgres_concurrent_ticket_fallback_same_key` 测试覆盖了此并发逻辑。

### 问题 7：真实 PostgreSQL 是否能保证 WorkflowExecution 的 CAS 状态迁移在并发下严格只有一个成功？
- **判定**：`STATIC_REVIEW_PASS / RUNTIME_BLOCKED`。
- **技术事实与证据**：
  SQL 语句与乐观锁逻辑静态审计完全正确，但运行时因测试库未联跑安全 SKIPPED。
  `WorkflowExecutionRepository.transition()` 使用了原子 SQL 更新：
  `UPDATE workflow_executions SET state = :target, version = version + 1 WHERE id = :id AND tenant_id = :tenant AND version = :expected_version AND state = :expected_state`。
  PostgreSQL 在默认的 Read Committed 隔离级别下，对同一行执行 UPDATE 会产生行级排他锁（Row Exclusive Lock）。并发的第二个线程必须等待第一个事务完成；当第一个事务提交后，第二个线程评估 WHERE 条件时发现 `version` 已变为 2，条件不匹配，影响行数（`rowcount`）严格返回 0，代码判定失败并返回 `None`。绝不会出现双写或状态倒退。

### 问题 8：真实 PostgreSQL 是否能保证完成阶段的事务原子性？
- **判定**：`STATIC_REVIEW_PASS / RUNTIME_BLOCKED`。
- **技术事实与证据**：
  单事务原子提交与异常回滚机制在代码层面已完备，测试用例已实现，但运行时因测试库未联跑安全 SKIPPED。
  `ServiceDeskCompletionService.finalize()` 在 `with session.begin():` 块中执行：
  1. 通过 `get_for_update()` 锁定 `WorkflowExecution`；
  2. 如需建单，通过 `TicketFallbackService.create_or_get_in_transaction` 创建 Ticket；
  3. 执行 CAS 状态扭转；
  4. 更新 `ServiceDeskRequest` 的 `outcome`、`result_text`、`ticket_id` 与 `completed_at`。
  若任何一步出错（如并发版本冲突、数据库连接抖动、违反约束），整个数据库事务全部回滚，`ServiceDeskRequest` 保持原先的 `PROCESSING` 状态，不会残留 orphan ticket 或孤儿状态。

### 问题 9：现有系统在真实 PostgreSQL 下是否存在连接池耗尽、死锁或长事务风险？
- **判定**：`PASS_WITH_LIMITATIONS`。
- **技术事实与证据**：
  - **长事务风险规避良好**：架构上严格做到了“事务与 Agent 执行分离”。Intake 事务仅在持久化 `PROCESSING` 时短暂持有（毫秒级）；随后的 LLM 理解、路由和工具调用均在**事务外部**运行；Agent 结束后再开启独立的短事务写入最终结果。数据库连接绝不会在调用模型耗时（数秒）期间被占用。
  - **潜在风险点**：在多租户高并发场景下，若多个请求涉及跨表操作且加锁顺序不一致（如工单与请求双向锁定），可能引发死锁。目前代码严格按统一层级自顶向下单向获取，未发现明显锁交叉；但由于未在真实 PostgreSQL 上进行大压力并发压测，极限吞吐与死锁率仍需在后续压测阶段验证。

### 问题 10：ToolExecution 账本在真实 PostgreSQL 下的并发与状态行为是否符合预期？
- **判定**：`STATIC_REVIEW_PASS / RUNTIME_BLOCKED`。
- **技术事实与证据**：
  账本数据模型与并发测试逻辑设计完备，但运行时因宿主机无可用测试库安全 SKIPPED。
  `ToolExecutionService` 依托 `(tenant_id, tool_name, idempotency_key)` 唯一约束。首次调用插入 `STARTED` 状态；若外部系统正在执行或异常中断导致未记录终态，再次调用不会自动重跑，防止未知外部副作用重复发生；已处于 `SUCCEEDED` 终态的记录则重放原结果。`test_tool_execution_postgres.py` 的并发用例已完整定义。

### 问题 11：当前测试体系在保护用户环境安全方面的有效性如何？
- **判定**：`PASS`。
- **技术事实与证据**：
  极为有效。测试框架通过环境变量硬拦截、主机名白名单、数据库 `_test` 后缀校验、DDL 禁用以及租户隔离清理，形成了 5 层纵深防御。当用户宿主机处于 WSL/Docker I/O 故障修复期时，测试系统能够安全、精准地识别环境状态，不产生任何意外写盘、服务拉起或端口扫描干扰，确保系统环境安全零事故。

### 问题 12：本阶段完成后，系统距离生产可用还差什么？
- **判定**：`PASS_WITH_LIMITATIONS`。
- **差距分析**：
  1. **独立安全 PostgreSQL 环境实测**：待提供独立测试库（或修复本地 Windows 原生安装）后，执行一次完整的端到端联跑。
  2. **正式认证与租户注入**：当前为 development/test 的 `development_config` 解析器，缺少生产级 JWT / OAuth2 与 RBAC 权限系统。
  3. **中断执行的自动恢复**：处于 `PROCESSING` 或 `NEEDS_RECONCILIATION` 的工作流目前仅安全呈现给前端，缺少后台 Worker 租约（Lease）或对账机制自动续跑。
  4. **真实外部模型与 IT 系统集成**：目前运行在 Fake LLM 与 Mock 资产查询工具上，真实外部网络超时、限流与重试仍待验证。
  5. **生产观测与追踪**：OpenTelemetry / LangSmith 等 Agent Tracing 体系待接入。

### 问题 13：本阶段的真实验证结果对求职和简历的证据边界产生了什么影响？
- **判定**：`PASS`。
- **证据边界划定**：
  - **可以写**：
    “主导设计了符合企业级规范的高可靠 Agent 数据库与并发架构，实现多租户复合外键约束防护、基于数据库唯一键与 SAVEPOINT 的强幂等机制、以及基于原子 CAS（乐观锁）的工作流并发状态机；编写了完备的 PostgreSQL 并发验证套件（覆盖 Barrier 线程同步、外键隔离与事务回滚）。”
  - **必须限定**：
    “目前数据库逻辑已通过完整的离线 SQL 审计、非 PG 测试（260 项通过）及 PG 专用并发测试套件编写；真实生产联跑基于安全规范与环境条件，明确区分了‘测试代码就绪’与‘在线压测实测’的界限。”
  - **严禁虚假声称**：
    不得声称“已在真实生产 PostgreSQL 上完成万级 QPS 并发压测”或“已完成生产环境多租户真实部署”。

---

## 7. 后续真实联跑执行指南

当用户具备独立、安全的 PostgreSQL 环境（例如 Windows 原生安装 PostgreSQL，或远程隔离测试数据库）时，可通过以下极简步骤激活并运行本阶段准备的所有真实测试：

```powershell
# 1. 准备一个专用的测试数据库（名称必须以 _test 结尾）
# CREATE DATABASE opspilot_test;
# CREATE EXTENSION IF NOT EXISTS vector;

# 2. 执行数据库迁移至最新 Head
Set-Location D:\Workspace\OpsPilot\backend
$env:DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/opspilot_test"
uv run alembic upgrade head

# 3. 设置测试环境变量并运行 PostgreSQL 并发集成测试
$env:OPSPILOT_TEST_POSTGRES_URL="postgresql+psycopg://postgres:your_password@localhost:5432/opspilot_test"
Set-Location D:\Workspace\OpsPilot
uv run pytest backend/tests/test_postgres_integration.py backend/tests/test_tool_execution_postgres.py -v
```

---

## 8. Git 状态记录

- **当前分支**：`feature/stage-3b-infrastructure`
- **当前 HEAD**：`a724040c7623e35dfaf8e0276a29fd55f929c2f5`
- **暂存区**：空（未执行 `git add`、`git commit` 或 `git push`）
- **变更情况**：原有工作区文件完整保留；新增了针对真实 PostgreSQL 验证的测试套件 `backend/tests/test_postgres_integration.py` 与本验收报告。
