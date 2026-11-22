# OpsPilot Milestone 2C.1 验收报告

## 1. 阶段目标

建立与现有数据库设计一致的 SQLAlchemy 2 类型化业务模型和 Alembic 迁移，为工单、知识数据、审批及 Agent 工作流持久化提供结构基础。本阶段未实现业务 API、Repository/Service、LangGraph 工作流或端到端事务服务。

## 2. 实现内容

模型采用 `Mapped[]` / `mapped_column()`、UUID 主键、UTC 时区时间字段、显式状态枚举和命名约束。JSON 字段在 PostgreSQL 使用 JSONB；知识分块的 pgvector `Vector` 列没有固定 embedding 维度。

按用户确认的既有设计，知识结构为 `knowledge_documents` + `knowledge_chunks`，以 `active_version`、`version` 管理版本，不另建 KnowledgeBase 或 DocumentVersion 表。Agent 执行实体使用设计命名 `workflow_executions`，并新增最小 `outbox_events`，供后续审批决策与待发布事件同事务写入。

共建立 17 张表：

| 表 | 核心字段 |
|---|---|
| `departments` | `id`, `tenant_id`, `name`, `parent_id` |
| `users` | `id`, `tenant_id`, `department_id`, `email`, `display_name`, `status`, `token_version`, `deleted_at` |
| `roles` / `permissions` | 租户角色名/描述；权限 `key`/描述 |
| `user_roles` / `role_permissions` | 租户、用户/角色/权限关联键 |
| `knowledge_documents` | `tenant_id`, `owner_department_id`, `title`, `source_name`, `status`, `active_version`, `classification`, `deleted_at` |
| `knowledge_chunks` | `tenant_id`, `document_id`, `version`, `ordinal`, `content`, JSON `metadata`, 无固定维度的 `embedding`, `content_hash` |
| `tickets` | `tenant_id`, requester/department/assignee、category、summary、description、priority/status、SLA、`version`、`idempotency_key`、`request_hash`、`deleted_at` |
| `ticket_messages` / `ticket_assignments` | 工单、作者/消息类型/正文及脱敏正文；分派前后处理人及原因 |
| `workflow_executions` | `ticket_id`, requester, `graph_thread_id`, state/current_node, attempt/lease, `version`, error_code, idempotency key/hash |
| `workflow_checkpoints` | 执行 ID、checkpoint key、JSON payload |
| `approval_requests` | 执行/工单、审批人、status、action summary、decision comment/time、version、expires_at |
| `tool_executions` | 执行 ID、tool name、idempotency key、request hash、status、result、error code、开始/结束时间 |
| `outbox_events` | 事件键、聚合标识、类型、JSON payload、状态、重试次数、可用时间/租约/发布时间 |
| `audit_logs` | tenant/actor 快照、action、resource、request_id、before/after 摘要、创建时间 |

| 领域 | 表 | 关键约束与索引 |
|---|---|---|
| 身份与权限 | `departments`, `users`, `roles`, `permissions`, `user_roles`, `role_permissions` | UUID 主键；租户范围内的部门名、用户邮箱、角色名唯一；用户 token_version 非负；关联表唯一；外键删除规则 |
| 知识 | `knowledge_documents`, `knowledge_chunks` | 文档状态、active_version 正数检查；分块版本正数、ordinal 非负；文档/版本/序号唯一；部门归属与文档级联外键 |
| 工单 | `tickets`, `ticket_messages`, `ticket_assignments` | 租户幂等键唯一；工单版本正数；消息正文非空；工单、负责人和消息查询索引；关系删除规则 |
| 工作流与审批 | `workflow_executions`, `workflow_checkpoints`, `approval_requests` | 执行幂等键和 graph thread 唯一；attempt 非负；审批决定时间与状态一致；Checkpoint 唯一键；版本列启用 ORM 乐观锁 |
| 工具执行 | `tool_executions` | 工具名/幂等键唯一；执行状态、请求哈希、结果摘要和时间字段 |
| 事务事件与审计 | `outbox_events`, `audit_logs` | Outbox 租户事件键唯一、attempts 非负；审计日志 ORM 行级与批量 UPDATE/DELETE 被拒绝 |

权限范围沿用已有设计：知识文档以 `owner_department_id` 表达部门归属，ACL 查询和租户过滤由后续服务层实施。本阶段没有建立 Tenant 表或知识库 ACL 关联表。由于还没有 Service 层，跨租户关联一致性和每条业务查询的租户过滤尚未由应用流程验证。

## 3. 迁移

- 新迁移：`backend/migrations/versions/0002_core_business_models.py`
- Revision：`0002_core_business_models`
- Down revision：`0001_enable_vector`
- 原迁移 `0001_enable_vector.py` 未修改。
- Upgrade 建立核心表、约束和索引；downgrade 按依赖逆序删除本阶段对象，不删除共享 pgvector 扩展。
- `backend/migrations/env.py` 导入模型包，使 Alembic `target_metadata` 能发现完整 metadata。
- 由 Alembic metadata diff 生成静态迁移内容，并在 PostgreSQL 方言下成功生成 offline upgrade 与 downgrade SQL。该证据不等同于连接 PostgreSQL 实际执行迁移。
- 后置审计修正：`0002_core_business_models.py` 中 9 个枚举生成的 CHECK 约束名已与 ORM metadata 的命名约定对齐。SQLite-only 迁移结构对比覆盖了列、索引、唯一约束、外键、CHECK 名称和枚举值；不构成 PostgreSQL 集成证据。

## 4. 验证结果

| 验证 | 结果 | 证据边界 |
|---|---|---|
| `uv run pytest` | 45 passed | SQLite 结构/约束行为及既有后端测试；不是 PostgreSQL 集成测试 |
| `uv run ruff check .` | 通过 | 全仓 Python lint |
| `uv run ruff format --check .` | 通过，63 files already formatted | 全仓格式检查 |
| `uv run mypy backend/app` | 通过，27 source files | 后端应用类型检查 |
| `uv run alembic history` | revision 链正确 | 0001 → 0002 |
| `uv run alembic upgrade head --sql` | 通过 | PostgreSQL 方言静态 SQL 生成，未连接数据库 |
| `uv run alembic downgrade 0002_core_business_models:0001_enable_vector --sql` | 通过 | PostgreSQL 方言静态 SQL 生成，未执行真实 downgrade |
| `git diff --check` | 通过 | 有两条 Git 行尾格式提示，不是 whitespace 错误 |

新增测试覆盖：17 张表 metadata 加载和 SQLite 建表、Alembic autogenerate 表发现与 revision 链、pgvector 维度未固定、工单幂等唯一约束、外键完整性、工单乐观并发冲突、审计日志 ORM 更新和批量删除保护。

pytest 有两条依赖/配置弃用警告：Starlette TestClient 使用 httpx 的弃用提示，以及 Alembic `path_separator` 配置提示；均未导致测试失败，本阶段未调整无关依赖或配置。

## 5. PostgreSQL、pgvector 与 Docker 状态

当前环境未发现 Docker、`psql` 或 `pg_isready` 命令，因此本阶段没有启动 PostgreSQL/pgvector 容器，也没有执行真实连接、数据库 upgrade/downgrade、扩展检查、索引检查或 PostgreSQL 集成测试。pgvector 类型只通过本地 SQLAlchemy metadata 和 PostgreSQL 方言离线 DDL 生成验证。**不得将此结果描述为真实 PostgreSQL 验证通过。**

## 6. 未实现与已知限制

- 事务边界目前只有 schema 支撑；工单状态与消息/审计原子提交、审批与 outbox 同事务、工具执行账本独立提交，仍需后续 Service 层实现和集成测试。
- 当前只有 ORM Session 路径的审计更新/删除保护；具备数据库直连权限的调用方仍可绕过应用层保护。若审计不可篡改需要更强保证，应在后续决策中评估 PostgreSQL trigger/权限策略。
- 尚未验证 PostgreSQL 对真实扩展、DDL、JSONB、Vector 类型及约束行为的接受情况。
- 尚未建立 Alembic 真实数据库回滚/重放证据。
- 模型使用枚举 CHECK 约束而非 PostgreSQL 原生 enum，以降低数据库 enum 迁移耦合；应用业务状态转换规则尚未实现。
- 时间字段使用 ORM `onupdate` 行为；原生 SQL 更新不会自动更新 `updated_at`。
- 没有增加 HNSW 索引，符合现阶段尚无数据规模证据的设计约束。

## 7. 岗位能力对应

- **AI 应用后端基础：** SQLAlchemy 2 typed ORM、关系和约束、UUID、JSONB/pgvector 类型映射。
- **可靠性基础：** 数据库幂等键、乐观锁、执行账本、审批状态约束和 outbox 数据结构，为后续恢复/去重实现提供持久化基础。
- **知识与权限基础：** 文档版本、部门归属、租户维度字段和向量列定义，为后续 ACL 检索及 RAG 索引提供结构。
- **工程交付：** Alembic 有序迁移、可逆 DDL、自动化 schema 行为测试、Ruff/MyPy 质量门禁。

以上仅证明数据模型与静态迁移基础，不代表已实现完整 Agent、RAG、权限服务、审批恢复或生产部署能力。

## 8. 下一阶段建议

进入 2C.2 前，先在可用 Docker/PostgreSQL + pgvector 环境中验证 0001→0002 升级、检查表/约束/Vector 列、执行 0002→0001 downgrade 并再次 upgrade。通过后再实现 Repository/Service 事务边界和工单核心流程；届时为跨租户关联、状态流转、并发审批和幂等副作用补充 PostgreSQL 集成测试。

## 9. 阶段结论

代码质量检查、SQLite 行为测试和离线 PostgreSQL DDL 检查通过，可提交人工审查。真实 PostgreSQL/pgvector 迁移尚未验证，必须在后续数据库集成验收中补齐。

2C.1 初次交付时 45 项测试通过；后置审计后的当前结果为 46 项通过。当前阶段结论以 `STAGE_3B_MILESTONE_2C1_POST_AUDIT_REPORT.md` 为准。

`READY_FOR_2C2_REVIEW`（仅代表初次代码交付可供审查；PostgreSQL 后置验收未完成，不代表允许进入 2C.2）
