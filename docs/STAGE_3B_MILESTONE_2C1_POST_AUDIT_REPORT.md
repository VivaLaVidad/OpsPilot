# OpsPilot Milestone 2C.1 后置审计与 PostgreSQL / pgvector 集成验收

日期：2026-11-17
分支：`feature/stage-3b-infrastructure`
基线 HEAD：`a724040c7623e35dfaf8e0276a29fd55f929c2f5`
最终状态：`BLOCKED_ON_POSTGRESQL_ENVIRONMENT`

## 1. 审计范围与工作区边界

本次重新阅读数据库、架构、Agent、安全知识、评测可观测性、实施计划和 ADR 设计文档，并检查 2C.1 全部模型、数据库资源生命周期、迁移和测试。没有创建 commit、push、修改基线提交或开展 2C.2。

唯一代码修正是确认并修复 2C.1 migration 中 9 个枚举 CHECK 约束名与 ORM metadata 不一致的问题，并增加 SQLite 迁移结构对比回归测试。没有修改业务模型字段或增加租户复合外键，也没有实现业务层。

当前工作区有未提交的 2C.1 文件及本次新增报告/测试改动；没有清理或覆盖既有修改。当前分支和 HEAD 与审计开始时一致。

## 2. 环境信息

| 项目 | 实测 | 状态 |
|---|---|---|
| Python | 3.12.7 | 可用 |
| SQLAlchemy | 2.1.9 | 可用 |
| Alembic | 1.20.1 | 可用 |
| pgvector Python 包 | 0.5.1 | 可用；只验证 Python 类型与 DDL 生成 |
| Docker CLI | 未安装/不可调用 | BLOCKED |
| Docker Compose Plugin | `docker` 命令不可调用 | BLOCKED |
| PostgreSQL 服务 | 未发现 Windows PostgreSQL 服务 | BLOCKED |
| psql / pg_isready | 不可调用 | BLOCKED |
| localhost:5432 | TCP 不可达 | BLOCKED |
| 项目 `.env` | 不存在；未输出任何环境变量值 | 仅环境检查 |
| Compose 镜像 | `pgvector/pgvector:pg16` | 配置已读；没有拉取或启动容器，服务端版本未验证 |

由于 PostgreSQL 环境缺失，本报告没有连接任何数据库，没有执行真实数据库 DDL、系统目录检查或 PostgreSQL 行为测试。

## 3. 模型与迁移审计

### 3.1 ORM 注册、类型和约束

17 个模型均注册到同一 `Base.metadata`，关系 Mapper 可配置。表清单与任务书一致：

`departments`, `users`, `roles`, `permissions`, `user_roles`, `role_permissions`, `knowledge_documents`, `knowledge_chunks`, `tickets`, `ticket_messages`, `ticket_assignments`, `workflow_executions`, `workflow_checkpoints`, `approval_requests`, `tool_executions`, `outbox_events`, `audit_logs`。

- UUID 主键、`Mapped[]` / `mapped_column()` 类型化映射均已使用。
- 业务时间列使用 `DateTime(timezone=True)`；共享 `TimestampMixin` 的 `updated_at` 是 SQLAlchemy ORM `onupdate=func.now()`，不是数据库 trigger，绕过 ORM 更新时不会自动变化。
- `audit_logs` 仅含 `created_at`，符合追加审计记录模型；actor 删除时 `actor_id` 置空，`actor_snapshot` 可保留主体摘要。
- 状态枚举以字符串值和 CHECK 约束持久化；非法值由数据库约束拒绝。默认状态主要是 ORM Python default，不是所有字段都有数据库 `server_default`，因此直接 SQL 写入必须显式提供值。
- JSON 字段通过 PostgreSQL JSONB variant 映射；`knowledge_chunks.embedding` 为 `Vector(dim=None)`，没有固定维度，也没有未经规模验证就增加 HNSW 索引。
- `Ticket`、`WorkflowExecution`、`ApprovalRequest` 使用 `version_id_col`。该乐观锁保护 ORM 更新路径，Core/raw SQL 更新不会自动应用 ORM version 条件。
- 检查到的显式查询索引没有额外孤立的重复项；租户范围查询主要由以 `tenant_id` 开头的复合索引/唯一键支持。
- ORM cascade 与数据库 `ON DELETE` 规则总体一致：如工单消息/分派和知识分块随父项删除；关键业务记录多使用 RESTRICT。软删除策略仍需业务服务执行。

### 3.2 ORM 与 migration 一致性

最初对 migration 的 SQLite 结构比对发现枚举类型产生了不同的 CHECK 名称：migration 原先用裸枚举名，metadata 使用命名约定后的 `ck_<table>_<enum>` 名称。虽然枚举值相同，名称不一致会使 Alembic 反复报告 schema 差异。

已在 `0002_core_business_models.py` 中将 9 个枚举 CHECK 名称改为 metadata 命名，并增加测试，执行 0002 的 upgrade/downgrade 操作于独立内存 SQLite，再对比 17 张表的列、索引、唯一约束、外键、CHECK 名称及枚举允许值。该 SQLite 结构比对通过。它只证明 ORM/迁移在 SQLite 可表达结构的一致性，**不是 PostgreSQL migration integration test**。

离线 PostgreSQL 方言 SQL 的 upgrade/downgrade 生成也通过；未在真实 PostgreSQL 上执行，因此 server default 反射、pgvector extension、PostgreSQL 系统目录对象和真实回滚仍为 BLOCKED。

### 3.3 多租户数据隔离

设计文档将 OpsPilot MVP 定义为单组织；`tenant_id` 是核心业务行的隔离预留，不是已交付的完整多租户安全边界。当前数据库没有 Tenant 表，且被审计的 24 条外键全部只引用单列业务 ID，没有一条用 `(tenant_id, foreign_id)` 复合外键。**因此数据库允许外键目标存在但属于不同 tenant_id 的行。**

| 关系 | 当前 DB 可阻止不存在的 ID | 当前 DB 可阻止跨 tenant 错配 | 建议责任 |
|---|---:|---:|---|
| `users.department_id` → departments | 是 | 否 | 应用从认证主体派生 tenant；若启用多租户，使用 `(tenant_id, department_id)` 复合外键 |
| `departments.parent_id` → departments | 是 | 否 | 单组织 MVP 服务校验同组织；多租户时复合自引用 FK |
| `knowledge_documents.owner_department_id` → departments | 是 | 否 | ACL 查询由服务端主体计算；多租户时复合 FK |
| `knowledge_chunks.document_id` → knowledge_documents | 是 | 否（chunk 自有 tenant 可与 document 不同） | 这是检索 ACL 的高风险一致性关系；进入 RAG 前建议以 `(tenant_id, document_id)` 复合 FK 固化继承关系 |
| `tickets.requester_id / department_id / assignee_id` | 是 | 否 | 服务层在一个事务内校验 requester、assignee、department 均属于认证 tenant；多租户上线前考虑复合 FK |
| `user_roles` 的 user/role 与 `role_permissions` 的 role | 是 | 否 | 角色授权关系由服务层校验；多租户 RBAC 前建议复合 FK；`permissions` 当前是全局权限定义，不要求 tenant 列 |
| `ticket_messages` / `ticket_assignments` 的 ticket 与 author/assignee | 是 | 否 | 服务层资源授权；多租户前复合 FK 可防止跨租户挂接历史记录 |
| `workflow_executions` 的 ticket/requester | 是 | 否 | 从执行主体派生 tenant，Service 校验；多租户前复合 FK |
| `approval_requests` 的 execution/ticket/approver | 是 | 否 | 审批权限必须在服务层校验指定审批人；多租户前复合 FK，审批决策仍需事务锁/CAS |
| `tool_executions.execution_id` | 是 | 否 | 多租户前复合 FK；执行账本按服务端 execution 作用域读写 |
| `audit_logs.actor_id` | 是 | 否 | actor 是可空审计引用，保留快照；服务层按 tenant 授权查询，不建议为此改变 SET NULL 语义 |
| `workflow_checkpoints.execution_id` | 是 | 不适用：表无 tenant_id | 由 execution_id 继承归属；敏感 payload 的最小化/加密和大小限制由服务层落实 |

在当前单组织 MVP 中，不必为了“多租户”标签立即给所有外键机械增加复合键；但 tenant_id 必须由可信认证/配置上下文派生，不能由请求体任意指定。进入 Repository/Service 前应明确采用“单组织固定 tenant + 服务层强制一致性”还是“即刻支持多租户 + 关键关系复合 FK”。若未来启用多租户，单靠查询 filter 或前端控制不够；数据库 FK 与服务级 ACL 是不同防线。

### 3.4 幂等与并发

- `tickets (tenant_id, idempotency_key)`：符合租户范围的请求幂等；服务必须比较 `request_hash`，同 key 不同请求内容应返回冲突，不能静默复用结果。
- `workflow_executions (tenant_id, idempotency_key)` 及 `(tenant_id, graph_thread_id)`：租户范围唯一，范围合理；request hash 冲突处理仍由服务实现。
- `tool_executions (tool_name, idempotency_key)`：符合当前 `DATABASE_DESIGN.md`，但 key 没有 tenant 作用域。两个 tenant 对同一工具使用相同/可重放 key 时，第二次会被唯一约束拒绝；若服务只按 tool_name/key 查账本，还可能错误关联另一个 tenant 的执行结果。若 key 来自 workflow 派生的全局随机 ID，概率较低，但 schema 未保证这一点。**建议在提供多租户/客户端 key 前，将唯一范围改为 `(tenant_id, tool_name, idempotency_key)`，并将同 key 不同 request_hash 处理为显式冲突。** 这需要新的迁移和服务测试，当前未擅改。
- `approval_requests` 有 version 乐观锁与 status/decided_at 一致性 CHECK，但没有数据库级单个 execution 仅一个 PENDING 请求的唯一约束。设计说明将待决唯一性放在事务控制；Service 必须锁定 execution/审批行或用 CAS，并在同一事务写 decision/outbox。
- `workflow_checkpoints (execution_id, checkpoint_key)` 防止同一执行同 key 重复；是否允许覆盖 checkpoint 应由持久化策略明确。
- Ticket/Workflow/Approval 乐观锁只在 ORM unit-of-work 路径生效，原生更新必须显式携带 `version` 比较并递增。

### 3.5 Outbox

表具备 `event_key`、唯一键 `(tenant_id, event_key)`、`status`、`attempts`、`available_at`、`lease_until` 和 `last_error_code`，足以承载审批决策与待发布事件在同一数据库事务提交。它本身不保证审批写入和事件写入处于同一事务，也不实现 worker。

后续 worker 必须以短事务 `SELECT ... FOR UPDATE SKIP LOCKED` 领取到期 PENDING 或 lease 过期的 PROCESSING 事件，原子设置 PROCESSING/lease/attempts；发布成功后标记 PUBLISHED 和 published_at；可重试错误更新 available_at，达到策略上限后 FAILED 并可人工重放。进程在外部发布成功、DB 尚未标记 PUBLISHED 时仍可能重复投递，因此消费者/执行端需幂等。当前没有领取锁、过期恢复、失败重试、PUBLISHED 语义实现或测试；不能从字段存在推断机制已完成。

### 3.6 AuditLog 保护边界

当前试验证据：ORM 实例 UPDATE、实例 DELETE、SQLAlchemy ORM bulk UPDATE、bulk DELETE 均被拒绝。SQLAlchemy Core 直接使用 Engine/Connection 执行 UPDATE 则可以修改记录。当前没有 PostgreSQL trigger，也没有数据库角色/权限配置。因此这是 **ORM 应用层保护**，不是数据库级不可篡改保证；拥有直接 DB 写权限的代码/账号仍能篡改。若后续审计需防应用账号误改，应另行设计 PostgreSQL trigger 或只授予 INSERT/SELECT 的审计写入角色，并验证迁移和权限。

## 4. 真实 PostgreSQL 验收清单

本次全部因环境缺失而 BLOCKED：

| 项目 | 结果 | 证据/原因 |
|---|---|---|
| 空库 `alembic upgrade head` | BLOCKED | PostgreSQL 不可用 |
| pgvector extension | BLOCKED | 未运行 PostgreSQL；仅读到 Compose 镜像配置 |
| 17 表及系统目录检查 | BLOCKED | 没有真实数据库连接 |
| 外键/唯一/CHECK/索引真实检查 | BLOCKED | SQLite metadata 对比不能替代 PG |
| JSONB 写入/查询 | BLOCKED | 未执行 PostgreSQL SQL |
| Vector 写入/读取/无维度验证 | BLOCKED | 仅通过 Python 类型及 PostgreSQL offline DDL |
| UUID、时区、乐观锁、真实约束行为 | BLOCKED | SQLite 行为测试不能证明 PG 行为 |
| 真实 downgrade 到 0001 | BLOCKED | 未执行 |
| 确认扩展保留、再次 upgrade | BLOCKED | 未执行 |

## 5. 自动化检查

| 命令 | 结果 |
|---|---|
| `uv run pytest` | 46 passed，2 warnings |
| `uv run ruff check .` | 通过 |
| `uv run ruff format --check .` | 通过，65 files already formatted |
| `uv run mypy backend/app` | 通过，27 source files |
| `uv run alembic history` | 0001 → 0002，head 为 0002 |
| `uv run alembic upgrade head --sql` | 通过，仅 PostgreSQL 方言 offline SQL 生成 |
| `uv run alembic downgrade 0002_core_business_models:0001_enable_vector --sql` | 通过，仅 PostgreSQL 方言 offline SQL 生成 |
| `git diff --check` | 通过；Git 对两个历史修改文件提示 LF/CRLF 转换信息，不是空白错误 |

46 项 pytest 包含 SQLite 模型约束测试及 SQLite 执行 0002 upgrade/downgrade 的结构对比测试；均不计为 PostgreSQL 集成测试。两项警告为 Starlette TestClient/httpx 弃用提示和 Alembic `path_separator` 配置提示。另对本轮全部 14 个已修改/未跟踪文件执行了行尾空白扫描，结果为 0；`git diff --check` 自身仅覆盖已跟踪差异。

## 6. 问题分级

### P0

无已确认的 P0。

### P1：进入 Repository / Service 设计前必须处理

1. **数据库集成验收缺失。** PostgreSQL/pgvector upgrade、系统目录、行为、downgrade、re-upgrade 全未执行；是当前阶段最终阻断项。
2. **租户一致性责任需定案。** 单组织 MVP 可以由认证上下文锁定唯一 tenant 并由服务验证关联；但当前 FK 不防止跨 tenant 关联。进入业务 Service 前须将这条强制规则写入测试；如果要支持多租户，先评审并迁移关键复合外键。
3. **工具执行幂等键 scope。** 当前符合既有 DB 设计，但跨 tenant 同 tool/key 会冲突。若工具 key 不是全局唯一且可信生成，应在 2C.2 前将唯一键改为包含 tenant_id，并为 request_hash 冲突行为写测试/迁移。

### P2：在对应能力实现前处理

1. Outbox worker 的并发领取、lease 过期恢复、attempt/backoff、PUBLISHED/FAILED 语义和重复投递幂等。
2. AuditLog 目前只防 ORM Session 操作；若要求防止直接 SQL 或数据库账号篡改，需 trigger/权限隔离及集成测试。
3. 审批 pending 唯一性和所有状态转换需要 Service 事务锁/CAS 与故障注入测试。
4. `updated_at` 不是数据库触发器；如果允许 raw SQL 更新，需明确由调用方更新时间或改为 DB trigger。

### P3：后续优化

按真实检索规模评估 HNSW；按实际审计保留策略实现归档/保留任务。当前没有数据证据支持提前引入。

## 7. 推荐的隔离 PostgreSQL 环境与下一次命令

本机当前无需进行任何安装操作。准备 Docker Desktop（带 Compose Plugin）后，可用 Compose project name 隔离项目网络/命名卷，并使用专用数据库名、用户和非默认本地测试密码；不要复用开发或真实数据卷。现有 Compose 镜像是 pgvector 官方镜像配置 `pgvector/pgvector:pg16`。首次启动前先检查专用 project 的卷名是否已存在，确认其属于 disposable 测试环境；不要执行 `down -v` 或 volume prune。

PowerShell 示例（密码只在当前进程环境变量中设置，不写入报告或 `.env`）：

```powershell
$env:POSTGRES_DB = "opspilot_2c1_audit"
$env:POSTGRES_USER = "opspilot_audit"
$env:POSTGRES_PASSWORD = "replace-with-a-local-disposable-password"
$env:POSTGRES_PORT = "55432"
docker compose -p opspilot-2c1-audit up -d postgres
docker compose -p opspilot-2c1-audit ps
docker compose -p opspilot-2c1-audit exec -T postgres pg_isready -U $env:POSTGRES_USER -d $env:POSTGRES_DB
$env:DATABASE_URL = "postgresql+psycopg://opspilot_audit:replace-with-a-local-disposable-password@127.0.0.1:55432/opspilot_2c1_audit"
uv run alembic upgrade head
```

随后按本任务书用 PostgreSQL 系统目录/Inspector 与独立集成测试检查 extension、17 表、列类型、约束、索引及行为；再执行 `uv run alembic downgrade 0001_enable_vector`、验证业务表删除而 vector 扩展保留，最后 `uv run alembic upgrade head` 再验一次。完成后可停止该专用 Compose 服务；不要删除或清理不确定归属的卷。若环境变量由 shell 直接设置，须确保应用进程读取同一组数据库配置，不打印连接串。

## 8. 是否允许进入 2C.2

**当前不建议进入 2C.2。** 先准备隔离的 PostgreSQL + pgvector 测试环境，完成空库升级、数据库对象/行为验证、降级和重新升级；同时在 2C.2 设计审查中明确 tenant 来源与跨租户关联责任，并决定 ToolExecution idempotency key 的 scope。当前没有理由把 SQLite/离线 SQL 结果升级成 PostgreSQL 通过。

完成真实 PostgreSQL 验收且对上述 P1 作出设计决策后，再提交 2C.1 与审计报告，人工复核后进入 Repository/Service 阶段。当前结论严格为：

`BLOCKED_ON_POSTGRESQL_ENVIRONMENT`
