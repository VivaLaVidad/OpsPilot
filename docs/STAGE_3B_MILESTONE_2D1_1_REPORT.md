# Milestone 2D.1.1 实施报告

## 目标与范围

本阶段将员工提交的 IT 服务台问题作为业务数据持久化，并保证 `ServiceDeskRequest` 与 `WorkflowExecution` 在同一事务中创建或重放。没有接入 LLM、LangGraph、业务 API、真实 ITSM 或外部工具；本阶段也没有执行 PostgreSQL 实连或真实迁移。

## 实现内容

- `backend/app/db/models/service_desk.py:14` 定义 `ServiceDeskRequest`：UUID 主键、租户、请求人、原始正文、64 字符 SHA-256、关联工作流和统一时间戳。
- `backend/app/db/models/identity.py:49` 为用户增加 `(id, tenant_id)` 复合唯一约束，供租户复合外键引用；`backend/app/db/models/__init__.py` 注册新模型。
- 模型/迁移使用复合外键保证请求人与工作流属于同一租户；Repository 还要求工作流请求人和 ServiceDesk requester 一致。正文长度、非空指纹长度、每个 WorkflowExecution 仅关联一个服务台请求及租户/创建时间索引由数据库约束表达。
- `backend/app/repositories/service_desk_request.py:15` 提供租户范围读取和创建。创建时锁定并验证 ACTIVE、未软删除的请求人，以及当前租户、同一请求人的 WorkflowExecution；Repository 不提交或回滚。
- `backend/app/services/workflow_execution.py:75` 保留原有公开方法事务语义；`create_or_get_in_transaction`（第 97 行）复用原有校验、hash、幂等冲突处理和唯一约束竞争处理，不管理调用者的事务。
- `backend/app/services/service_desk_intake.py:53` 是业务入口。使用 NFC 规范化和首尾空白裁剪计算请求指纹，但只在首次写入时保存原始正文。一个 Service 层事务内创建/获取 WorkflowExecution 并写入 ServiceDeskRequest；异常时整体回滚。幂等重放不覆盖正文；同 key 不同语义返回 `IdempotencyConflict`。
- 请求正文不进入应用日志，也不进入返回 DTO。Tenant 和 requester 只通过服务端 `TenantContext` 传入；方法不接受客户端 tenant/requester 参数。
- `backend/migrations/versions/0003_service_desk_request.py:16` 新增 0003（down_revision 为 `0002_core_business_models`），不改 0001/0002。Upgrade 添加用户复合唯一约束、新表、复合外键、检查约束和索引；downgrade 只移除本阶段对象。用户约束使用 Alembic batch 操作以兼顾 SQLite schema 回归。

## 测试与验证证据

`backend/tests/test_service_desk_request.py` 覆盖首次持久化、NFC/hash 幂等重放、不同请求冲突、租户隔离、请求人状态/租户校验、Workflow 关联校验、数据库复合外键、唯一性/输入约束、两种写入失败回滚、Session 恢复和事务内 Workflow API 由调用方控制回滚。

`backend/tests/test_business_models.py` 扩展为核对 0002→0003 revision 链和 SQLite schema；它没有把 SQLite 结果表述成 PostgreSQL 集成测试。

本轮实际命令结果：

- `uv run pytest backend/tests --ignore=backend/tests/test_tool_execution_postgres.py -p no:cacheprovider -q`：**180 passed**，2 条现有弃用警告。
- `uv run ruff check .`：通过。
- `uv run ruff format --check .`：91 个文件均已格式化。
- `uv run mypy backend/app`：42 个源文件无错误。
- `uv run alembic upgrade head --sql`：仅离线 SQL 生成成功，并检查到 0003 建表、用户复合唯一约束、请求关联唯一约束和工作流复合外键语句。
- `uv run alembic downgrade 0003_service_desk_request:0002_core_business_models --sql`：仅离线生成 0003 downgrade SQL 成功，并检查到删除请求表及新增用户约束的语句。
- `git diff --check`：退出码 0；Git 对已有 CRLF/LF 文件显示行尾转换提示，不是 whitespace 错误。

测试中的 SQLite migration 回归实际执行 0002、0003 的 DDL 并与 ORM metadata 比较。该项只证明 SQLite 上的结构回归。Alembic offline SQL 不连接数据库，也不证明 PostgreSQL 迁移已成功。

## 未验证边界与风险

- PostgreSQL/pgvector 服务未启动、未连接；0003 upgrade/downgrade、复合外键及并发幂等行为没有真实 PostgreSQL 证据。
- Docker、WSL、PostgreSQL 均未运行；没有执行任何数据库迁移。
- 目前没有面向员工的 HTTP intake API，也没有正式 JWT/RBAC；调用者必须从现有服务端可信上下文构造 `TenantContext`。
- SQLite 的 `FOR UPDATE` 不提供 PostgreSQL 行锁证明。并发请求语义仍需后续显式授权的 PostgreSQL 集成验收。
- 本地测试有两条弃用警告：Starlette `TestClient` 对当前 httpx 组合的提示，以及 Alembic `path_separator` 提示；它们不是本阶段新增业务逻辑失败。

## 问题分级

- P0：本阶段测试范围内未发现阻止性问题。
- P1：PostgreSQL migration 和并发语义尚未验收，是后续数据库环境恢复后的必要工作；不代表已验证通过。
- P2：现有依赖/配置弃用警告待单独评估，本阶段未扩大范围处理。

## 岗位价值与简历证据

本阶段提供 SQLAlchemy 2 业务实体、租户复合外键、租户范围 Repository、Service 事务所有权、请求指纹幂等和失败回滚的代码及 SQLite 测试证据。可准确表述为：

> 为企业 IT 服务台请求实现 SQLAlchemy 2 持久化与租户复合外键；通过 Service 统一事务边界，将请求记录与 WorkflowExecution 原子关联，并以规范化 SHA-256 指纹处理幂等重放与内容冲突；通过 SQLite 约束和回滚测试验证本地行为。

不得写成已经完成 Agent、LangGraph、LLM Tool Calling、正式多租户认证，或 PostgreSQL 并发/生产验证。

## Git 与阶段状态

- 起始/结束分支：`feature/stage-3b-infrastructure`。
- 起始/结束 HEAD：`a724040c7623e35dfaf8e0276a29fd55f929c2f5`。
- 本阶段没有执行 add、commit、push、reset、clean、stash，也没有切换分支。
- 项目在任务开始前已存在未提交和未跟踪内容；它们均予以保留。最终 `git status --short` 会列出整体工作区，而不把这些历史内容误归为本阶段新增。

## 下一阶段唯一建议

进入 **Milestone 2D.1.2：结构化问题理解与模型适配层**。先定义 Pydantic 故障描述 schema 和统一 LLM adapter，再用 Fake LLM 测试合法输出、坏 schema、超时/异常；可选接入单一 OpenAI-compatible 模型，但须由配置显式启用并保护密钥。暂不加入 LangGraph、RAG、MCP、审批或前端，待这一层接口和失败语义验收后再连接工作流。
