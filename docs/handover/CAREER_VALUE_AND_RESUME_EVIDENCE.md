# OpsPilot 求职价值与简历证据边界

目标方向：应届 AI Agent 应用工程师、大模型应用开发工程师、Python AI 后端工程师、AI Native 全栈工程师。OpsPilot 当前能展示的核心是**受业务约束的单 Agent 服务台闭环**，不能被描述为已上线企业生产平台。

项目组合的差异化：用户已有 OmniEdge（工作流/多节点自动化）、Project Claw（多 Agent/MCP/交互工具）和 Hybrid Planner（LLM+传统规划；仓库映射仍待确认）。OpsPilot 的工作重点应放在企业服务台可靠性、数据权限、工单与执行账本、RAG ACL 和可测评证据，避免以重复 Multi-Agent 功能作为卖点。

## A. 可写进简历且有代码/测试证据

| 能力 | 代码与测试证据 | 可用表述 |
|---|---|---|
| FastAPI + SQLAlchemy 业务 API | `backend/app/api/v1/service_desk.py`; `test_service_desk_api.py` | 实现服务台请求 POST/GET API，结合 SQLAlchemy 持久化执行结果并支持幂等查询重放。 |
| LangGraph 单 Agent | `backend/app/agent/workflow.py`; `test_agent_workflow.py` | 基于 LangGraph 构建 IT 软件访问诊断单 Agent 流程，使用结构化状态和条件路由区分答复、澄清、只读查询与人工工单分支。 |
| 结构化模型适配 | `agent/schemas.py`, `agent/service.py`, `agent/llm.py`; `test_agent_understanding.py`, `test_openai_compatible_adapter.py` | 使用 Pydantic 校验模型结构化输出，提供 Fake 和 OpenAI-compatible adapter 接口，并覆盖超时/非法输出失败关闭。 |
| 受控工具调用 | `agent/tools/service_status.py`, `agent/tools/execution.py`; `test_agent_workflow.py` | 将工具能力限制为 CRM/BUILD_CONSOLE 本地只读状态查询，由后端白名单规则选择，未让模型生成任意工具目标。 |
| 执行幂等与状态账本 | `services/tool_execution.py`, `db/models/workflow.py`; `test_business_models.py`, `test_agent_workflow.py` | 使用 tenant-scoped ToolExecution 唯一约束、canonical request hash 与状态账本实现安全结果重放和参数冲突拒绝；未知 STARTED 不自动重跑。 |
| 业务事务/回滚 | `services/service_desk_result.py`, `services/ticket_fallback.py`; `test_service_desk_result.py` | 在短事务中原子完成 Ticket 创建、Workflow CAS/关联和用户结果持久化，并测试 CAS 失败整体回滚。 |
| 配置/日志/请求上下文 | `core/config.py`, `core/middleware.py`, `core/logging_*`; corresponding logging/config tests | FastAPI 应用生命周期、request_id ContextVar 与结构化日志/敏感字段过滤有实现和自动化测试。 |

建议简历综合表达（以当前证据为限）：

> 使用 FastAPI、SQLAlchemy 2 与 LangGraph 实现企业 IT 软件访问服务台单 Agent 闭环；通过 Pydantic 结构化理解、确定性工具白名单、ToolExecution 幂等账本、Workflow CAS 和事务化 Ticket fallback 管理请求执行与重复提交。基于 Fake LLM/只读 Mock 与 SQLite 测试覆盖主流程、异常、租户隔离和事务回滚；PostgreSQL 真实迁移与并发尚待验证。

## B. 可以写，但必须带限制条件

| 能力 | 限制条件 | 准确措辞 |
|---|---|---|
| OpenAI-compatible adapter | 当前有 SDK adapter 与 mocked/contract tests，未做真实供应商端到端调用 | “实现兼容 API 的 adapter 接口并用 mock 测试超时/解析边界”，不能说已稳定接入某家模型 |
| 多租户隔离 | tenant-scoped repo、复合键/FK 与 SQLite 负例可测；身份入口仅 dev/test config | “实现租户范围的数据访问与关键关系约束，SQLite 测试通过”，不可称生产多租户安全 |
| PostgreSQL | psycopg/pgvector 与 Alembic PostgreSQL DDL/offline SQL 配置存在 | “设计 PostgreSQL/pgvector 持久化并生成离线迁移 SQL”；未真实连接/upgrade |
| 服务台 Ticket fallback | 仅创建本地数据库 Ticket，不是真实 ITSM 队列/SLA/通知 | 明确“本地最小 Ticket fallback” |
| 幂等/异常恢复 | 对 HTTP request/Ticket/Tool ledger 有重放和安全未知状态；不自动恢复图 | 使用“安全重放/待对账”，不能称端到端自动恢复 |
| Agent 测试 | Fake LLM / local Mock tool；测试集覆盖确定性场景 | “用 Fake/Fault case 验证路由/失败边界”，不能称模型准确率评测 |

## C. 当前不能写进简历

- PostgreSQL 真实迁移、pgvector 检索、事务隔离、复合外键及并发幂等已经通过。
- 生产级 JWT/RBAC、正式 SSO、生产多租户认证和完备 ACL。
- RAG、BM25/Hybrid Search、引用溯源、知识导入或检索 Recall 提升。
- MCP Server/Client 真实协议交互。
- 多 Agent、A2A、planner swarm。
- 人工审批、LangGraph interrupt/checkpoint、进程重启后的自动恢复。
- 对外部 ITSM/企业服务进行了真实集成。
- 自动修改账号权限、服务器、数据库或企业环境。
- exactly-once 工具副作用、生产级容灾、高可用、Kubernetes 部署。
- OTel Agent Trace UI、完整 Evaluation/Bad Case 平台或 token/cost 性能指标。
- 项目已生产上线、企业实际使用、真实用户效果或虚构的准确率/性能提升。

## 适合投递岗位

1. 初级 AI Agent 应用工程师（强调 LangGraph、工具治理、状态/业务闭环）。
2. 大模型应用开发工程师（强调结构化输出、adapter、失败处理与集成测试）。
3. Python AI 后端工程师（强调 FastAPI、SQLAlchemy、事务、幂等、数据模型）。
4. AI Native 全栈岗位：目前后端证据更强；在 React/Vite 前端完成前不能把自己描述为已交付全栈产品。

## 面试官常见追问与回答线索

| 追问 | 代码入口 | 回答时应讲清 |
|---|---|---|
| 为什么用 LangGraph，而非一串函数？ | `agent/workflow.py::_build_graph` | 条件分支和状态可读、可测试；图本身不等于持久恢复；简单链适用于无分支流程 |
| LLM 如何避免越权？ | `agent/schemas.py`, `workflow.py::_route`, `api/dependencies/tenant.py` | 身份与目标不由模型决定；固定 allowlist 和 server context；当前并非 JWT/RBAC |
| 重复 POST 如何处理？ | `service_desk_intake.py`, `service_desk_api.py::submit_request` | key/hash 决定复用或冲突；重放不重跑图；新建条件才调 Agent |
| ToolExecution 怎样防重复？ | `services/tool_execution.py`, `agent/tools/execution.py` | 先登记、调用、再写 outcome；终态复用；STARTED/未知不得盲目重试；真实 PG race 未验证 |
| Ticket 和 Workflow 如何避免半完成？ | `services/service_desk_result.py`, `test_service_desk_result.py` | 短事务中 ticket、CAS/link、结果一起提交；测试 CAS 失败 rollback |
| 为什么用 SQLite 测试？ | `tests/test_business_models.py` | 快速 schema/约束/业务回归；不能替代 PostgreSQL 的 JSONB/pgvector/并发语义 |
| 怎么处理进程在工具调用后中断？ | `ToolExecutionStatus`, `ServiceDeskQueryService` | 标记未知并人工对账，不做 automatically exactly-once；目前没有恢复 worker/checkpoint |
| 真实模型验证了吗？ | `agent/llm.py`, adapter tests | 代码提供 adapter；Fake/HTTP mock 测试，不声称真实供应商端到端 |
| 为什么权限问题也建普通工单？ | `service_desk.py::_business_outcome`, `ticket_fallback.py` | 把受控动作交给人工 IT；没有执行权限修改，也没有 approval 状态机 |
| 简历价值的短板是什么？ | `README.md`, reports | PG 实证、真实 provider、认证、RAG、evaluation/trace、checkpoint 恢复和前端仍待完成 |

## 建议补充的面试知识

- PostgreSQL unique conflict、READ COMMITTED、savepoint/ON CONFLICT、CAS 与行锁的准确语义，并用真实测试支撑。
- Pydantic/LLM JSON mode 与受约束 JSON Schema 的差异；超时、重试、费用及敏感日志策略。
- 外部副作用与本地事务不能原子提交；idempotency、outbox、UNKNOWN reconciliation 与人工补偿。
- TenantContext 与身份认证/授权边界；复合外键何时防错，何时仍需 service authorization。
- RAG ACL 在检索前/生成前执行和引用验证；Evaluation 的人工标注真值和基准集版本控制。

详细代码入口和未验证边界见 `ARCHITECTURE_DECISIONS_AND_EVIDENCE.md` 与主交接文档。
