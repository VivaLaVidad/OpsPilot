# OpsPilot Milestone 2C.2 实施报告

日期：2026-11-19
分支：`feature/stage-3b-infrastructure`
基线 HEAD：`a724040c7623e35dfaf8e0276a29fd55f929c2f5`

## 1. 阶段结论

**结论：`PASS_WITH_LIMITATIONS`。** 租户上下文、tenant-scoped Repository、ToolExecution 幂等服务、状态更新、异常映射及 SQLite 行为测试已实现，代码质量门禁通过。两项 PostgreSQL 并发测试因本机未配置 `OPSPILOT_TEST_POSTGRES_URL` 而跳过；因此本报告不宣称 PostgreSQL 并发保证或真实 PostgreSQL 集成已通过。

本阶段没有启动 Docker、WSL 或 PostgreSQL，没有执行数据库连接或写操作，没有修改 0001/0002 迁移，也没有创建 0003。没有 commit 或 push。

## 2. 实际实现

### 2.1 Trusted Tenant Context

- `backend/app/security/tenant.py` 定义 `@dataclass(frozen=True) TenantContext`，字段为 `tenant_id`、`actor_id`、`source`。
- `resolve_development_tenant()` 只允许 `development` / `test` 环境，并要求显式 `DEVELOPMENT_TENANT_ID`；缺失配置或生产环境调用会失败关闭。
- `backend/app/api/dependencies/tenant.py` 从 `request.app.state.settings` 解析 tenant，不读取请求 body、普通 header 或 query。
- `backend/app/main.py` 将 App 使用的 `Settings` 放入 App state；`.env.example` 只说明如何显式配置，没有提供默认 UUID。
- `verified_auth` 只是类型边界；本阶段没有实现 JWT、用户认证或 RBAC。

### 2.2 Tenant-scoped Repository

- `backend/app/repositories/workflow_execution.py` 的 `get()` / `get_for_update()` 同时过滤 `id` 和 `tenant_id`。
- `backend/app/repositories/tool_execution.py` 的读取、锁定、创建和 UPDATE 均限定 tenant；结果 UPDATE 还匹配记录 ID、tool、幂等键和 `STARTED` 状态。
- 创建 ToolExecution 的 Repository 方法要求传入已由当前租户范围查询得到的 WorkflowExecution 对象，并校验对象 tenant；数据库复合外键仍负责最终父子租户完整性约束。
- Repository 不创建/关闭 Session，不提交或回滚，也没有引入通用 BaseRepository。

### 2.3 Canonical Hash 与 Service 事务

- `backend/app/services/tool_execution.py` 的 `canonical_request_hash()` 对 `execution_id`、`tool_name`、`operation_version` 和规范化参数做稳定 JSON 序列化，再以 UTF-8 计算 SHA-256。
- JSON 对象键必须是字符串；支持 JSON scalar、list、mapping；拒绝非有限浮点数和不支持类型。序列化固定 `sort_keys`、分隔符和 `allow_nan=False`，不包含时间戳、随机数或 HTTP header。
- `ToolExecutionService.register_or_get()` 要求干净 Session，以 `with session.begin()` 管理单次业务事务；先 tenant-scoped 验证父执行，再建立 `STARTED` 记录或返回现有 receipt。
- savepoint 由 Service 控制。只有目标唯一约束冲突才进入既有记录查询；PostgreSQL 使用诊断约束名识别，SQLite 测试路径检查具体唯一列。其他 `IntegrityError` 继续抛出，不转换成幂等冲突。
- `request_hash` 包含 `execution_id`，因此同租户/同工具使用同 key 但挂到不同 execution 会冲突。
- 返回的 `ToolExecutionReceipt` 是冻结 dataclass；结果映射和嵌套列表也转换为不可变结构。

### 2.4 Outcome 状态与错误映射

- 仅允许 `STARTED -> SUCCEEDED / FAILED / UNKNOWN`；重复写入相同终态和相同结果幂等返回，终态切换或结果变化抛 `InvalidToolExecutionTransition`。
- `UNKNOWN` 不自动恢复，`FAILED` 不自动重试；本阶段没有外部工具执行器。
- `backend/app/services/exceptions.py` 定义未找到、幂等冲突、并发更新和非法状态迁移异常；`backend/app/core/exceptions.py` 将未找到映射为安全 404，将冲突映射为安全 409。
- `backend/app/core/database_errors.py` 只将驱动确认连接失效或 SQLSTATE class 08 的错误视为数据库连接不可用。`backend/app/api/v1/health.py` 和通用异常处理使用同一规则；普通 SQLAlchemy 错误/完整性错误不会被误报成 503。

### 2.5 PostgreSQL 并发测试

`backend/tests/test_tool_execution_postgres.py` 提供两个真实并发测试：同 hash 两个连接竞争只创建一行；不同 hash 竞争只允许一个请求成功。测试只接受本机、数据库名以 `_test` 结尾且已有 0002 约束的显式连接；不会运行迁移或建表，并只清理本测试随机 tenant 下创建的行。

当前没有设置该测试 URL，两个用例均跳过，**测试源码存在不等于真实 PostgreSQL 并发已通过**。

## 3. 修改文件完整列表

### 本阶段修改或新增

- `.env.example`
- `backend/app/core/config.py`
- `backend/app/core/database_errors.py`（新增）
- `backend/app/core/exceptions.py`
- `backend/app/main.py`
- `backend/app/api/v1/health.py`
- `backend/app/api/dependencies/__init__.py`（新增）
- `backend/app/api/dependencies/tenant.py`（新增）
- `backend/app/security/__init__.py`（新增）
- `backend/app/security/tenant.py`（新增）
- `backend/app/repositories/tool_execution.py`（新增）
- `backend/app/repositories/workflow_execution.py`（新增）
- `backend/app/services/exceptions.py`（新增）
- `backend/app/services/tool_execution.py`（新增）
- `backend/tests/test_config.py`
- `backend/tests/test_health_api.py`
- `backend/tests/test_business_models.py`
- `backend/tests/test_service_exception_handlers.py`（新增）
- `backend/tests/test_tenant_context.py`（新增）
- `backend/tests/test_tool_execution_postgres.py`（新增，需 PostgreSQL 才能执行）
- `docs/design/DATABASE_DESIGN.md`
- `docs/knowledge/STAGE_3B_MILESTONE_2C2_ENGINEERING_NOTES.md`（新增）
- `docs/STAGE_3B_MILESTONE_2C2_IMPLEMENTATION_REPORT.md`（新增）

### 原有工作区内容，保留且本阶段未修改

- `backend/app/db/base.py`
- `backend/migrations/env.py`
- `backend/app/db/models/` 下已有的 2C.1 模型文件
- `backend/migrations/versions/0002_core_business_models.py`
- `backend/tests/test_business_models.py` 和两份 2C.1 报告原本已是未跟踪工作；本阶段仅在现有测试文件增加测试，其余模型、迁移和报告均未覆盖或删除。

## 4. 测试与质量门禁

本轮现场结果：

| 命令 | 结果 | 边界 |
|---|---|---|
| `uv run pytest` | **92 passed, 2 skipped**（94 collected） | 两个 skip 是 PostgreSQL 并发用例；当前 SQLite 测试不构成 PostgreSQL 证据 |
| `uv run ruff check .` | **通过** | 全仓 lint |
| `uv run ruff format --check .` | **通过，78 files already formatted** | 全仓格式检查 |
| `uv run mypy backend/app` | **通过，36 source files** | 后端应用代码类型检查 |
| `uv run alembic upgrade head --sql` | **通过** | 只生成 PostgreSQL 方言静态 DDL；未连接数据库、未执行 migration |
| `git diff --check` | **通过** | 有 LF/CRLF 转换提示；没有 whitespace error。该命令不覆盖未跟踪文件 |
| 本轮文件行尾空白扫描 | **未发现尾随空格** | 扫描了本阶段修改/新增文件 |

pytest 有两条已有依赖/配置警告：Starlette TestClient 使用 httpx 的弃用提示，以及 Alembic `path_separator` 配置提示。它们未导致测试失败，本阶段未改动无关依赖或 Alembic 配置。

约束名称检索结果：未发现旧的 `uq_tool_executions_tool_idempotency` 或旧单列外键名称。当前 ORM 与 0002 都使用 `uq_tool_executions_tenant_tool_idempotency`。`docs/design/DATABASE_DESIGN.md` 已改为租户级唯一约束和复合父子外键。`STAGE_3B_MILESTONE_2C1_POST_AUDIT_REPORT.md` 中关于旧约束的文字是 2026-11-17 历史审计快照，保留以呈现当时结论；本报告和当前设计文档记录后续修正结果。

## 5. 尚未验证或未实现

- **未通过真实 PostgreSQL/pgvector 验收：** 没有数据库连接、实际 migration、约束行为或 PostgreSQL 并发测试证据。Offline SQL 只是静态生成。
- **未实现认证/RBAC：** 当前 tenant 解析仅供显式配置的开发/测试环境使用；生产将 fail closed。
- **未实现外部工具执行：** ledger 不能证明外部副作用 exactly-once；STARTED 记录与外部调用之间仍存在崩溃窗口。
- **未实现自动重试、UNKNOWN 核实、执行恢复或人工补偿。**
- **未实现完整多租户外键覆盖：** 除已存在的 ToolExecution → WorkflowExecution 复合外键外，其他业务关系仍需逐项审查。
- Service 要求入口 Session 没有活动事务。未来认证依赖若在同一 Session 上先执行数据库查询，必须明确调整事务协调方式；本阶段没有认证数据库查询。
- PostgreSQL 并发假设为 READ COMMITTED。`create_engine()` 当前使用数据库默认隔离级别；部署若改用更强隔离级别，需要重新设计冲突读取/序列化失败处理并增加集成测试。

## 6. 求职表达边界

可以据当前代码和本轮测试描述：实现了显式租户上下文边界、tenant-scoped SQLAlchemy Repository、基于唯一约束和 request hash 的 ToolExecution 幂等服务、受限状态迁移，以及 SQLite 下的事务/隔离行为测试。

必须同时说明：PostgreSQL 并发用例未运行；没有实现 JWT/RBAC、完整多租户安全、外部工具副作用、exactly-once、自动恢复或 Agent 工作流。不能写“生产级多租户已验证”或“PostgreSQL 并发幂等已通过”。

## 7. 下一步建议

先在 Docker/WSL 环境恢复并确认安全后，使用专用本地 `_test` 数据库完成 0001→0002 的真实 migration 和本报告中的两个 PostgreSQL 并发测试；不需要改变已冻结的 P0/P1 约束。通过后再评审下一条纵向业务切片，不在本阶段扩展 RAG、MCP、LangGraph 或完整工单 API。
