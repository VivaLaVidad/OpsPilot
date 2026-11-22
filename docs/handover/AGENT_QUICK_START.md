# OpsPilot Agent Quick Start

## 项目是什么

OpsPilot 是面向企业内部 IT 服务台的单 Agent 应用工程项目，求职定位为应届 AI Agent 应用、大模型应用后端与 Python AI 后端岗位。核心目标是“能把 Agent 做成系统”：持久化请求、可信服务端身份、结构化模型理解、有限工具、工单回退、幂等、事务与可测试的执行边界。不是生产部署声明，也不是普通 ChatGPT 包装。

它需要与用户已有的 OmniEdge（多节点业务自动化）、Project Claw（Multi-Agent/MCP/工具）和 Hybrid Planner（LLM+传统规划，仓库映射有待确认）互补。OpsPilot 的差异方向是服务台业务约束、租户/ACL、可恢复执行与评测证据，而不是重复造多 Agent 系统。

## 当前真实阶段

Milestone 2D.1.4 已有 POST/GET 服务台 API、LangGraph 单 Agent、Fake/兼容 LLM Adapter、本地只读 CRM/BUILD_CONSOLE Mock、ToolExecution ledger、Ticket fallback 和持久结果重放。对应报告：`docs/STAGE_3B_MILESTONE_2D1_4_REPORT.md`。

最新历史全量非 PostgreSQL测试：260 passed、1 Alembic `path_separator` warning（见 2D.1.4 报告）。本交接任务没有重跑测试。PostgreSQL migration/并发、真实模型供应商、Docker/Compose 未验证。

## 技术栈

Python 3.12（项目约束 `>=3.11`）、FastAPI、Pydantic 2、SQLAlchemy 2、Alembic、PostgreSQL/pgvector 驱动、LangGraph、pytest、Ruff、MyPy、uv。准确锁定版本查 `pyproject.toml` 与 `uv.lock`，不要凭本页记忆升级。

## 主要目录

- `backend/app/api/`：依赖、Pydantic API schema、路由。
- `backend/app/security/tenant.py`：不可变 TenantContext 和 development/test resolver；不是 JWT。
- `backend/app/db/models/`：当前 18 个 ORM 类；没有 Tenant ORM 根模型。
- `backend/app/repositories/`：显式 tenant-scoped SQL 查询/写入，不负责 commit/rollback。
- `backend/app/services/`：事务、业务不变量、幂等、状态迁移。
- `backend/app/agent/`：LLM adapter、schema、StateGraph、白名单本地工具。
- `backend/migrations/versions/`：0001→0004；0004 未在真实 PG 执行。
- `backend/tests/`：SQLite/Fake 测试及一个未运行的 PostgreSQL 专用并发测试文件。
- `docs/design/`：设计/ADR；部分内容是规划，不代表已实现。
- `docs/STAGE_3B_MILESTONE_*_REPORT.md`：阶段证据。
- `docs/handover/`：本次 Agent 交接文件。

## 关键边界

- `POST /api/v1/service-desk/requests` 必须有 `Idempotency-Key`，body 只收 `message`；服务端解析 tenant/actor，部门由 `IT_SUPPORT_DEPARTMENT_ID` 配置。
- Intake 小事务先存原文、Workflow 和 `PROCESSING`；图/LLM/工具事务外执行。
- Completion 小事务原子写 Ticket、Workflow CAS/link 与答复。
- 相同请求重放读持久结果，不重跑图；不同 body 冲突。
- `ToolExecution.STARTED` 表示结果未知：返回 202 / `NEEDS_RECONCILIATION`，不自动重试。
- 当前没有 checkpoint/恢复 worker、真实权限变更、审批恢复、RAG/MCP/Eval UI。

## 首先遵守的 Git/环境规则

当前 branch `feature/stage-3b-infrastructure`，HEAD `a724040c7623e35dfaf8e0276a29fd55f929c2f5`。工作区已有大量 modified 和 untracked 文件；完整列表见主交接 Part 13 / 附录。不能 clean/reset/restore/stash，不覆盖既有文件，不 stage/commit/push。Docker WSL 曾有 I/O 故障；没有明确环境安全验收及授权前，不启动 Docker/WSL/PostgreSQL，不连接数据库，不运行真实迁移。

## 下一步建议

先做 Milestone 2D.1.4 独立只读代码审查。检查 API 事务与异常出口、Ticket fallback 幂等、result 重放、租户隔离、PROCESSING/STARTED 语义、0004 migration 与回滚设计。之后再单独设计安全的 PostgreSQL 测试库授权保护；不要继续扩张 Agent/RAG/前端来回避数据库验收。

当前不存在经验证的“干净环境一条命令完整演示”：请求依赖真实数据库中已存在的 ACTIVE requester 和同租户 IT 部门，PostgreSQL 尚未验证且没有受验收的初始化脚本。不要按 README 的 Fake LLM 配置就声称全系统无需数据库。安全演示可在通过数据库环境验收后展示 CRM 正常诊断、权限问题转 Ticket、GET 结果和幂等重放；RAG 引用、真实审批恢复、Trace UI 不属于当前 Demo。

审计证据索引和求职事实边界见同目录另外两份辅助文档。

发布节奏目标：先维护安全本地 Git 历史，阶段成熟后私有 GitHub 验证，项目完成敏感信息清理、README/架构/测试/演示材料后再公开。当前 remote 未配置；不要自行添加 remote 或推送。
