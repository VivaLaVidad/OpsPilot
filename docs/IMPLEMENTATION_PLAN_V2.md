# MVP实施计划 V2

每阶段先实现再验证；所有测试数据使用本地/合成资料，真实指标仅从执行报告生成。

## 当前进度（截至 Milestone 2D.1.4）

- 已实现：FastAPI 应用与数据库 Session 生命周期、结构化请求日志、SQLAlchemy 业务模型、Alembic 0001/0002、租户范围 Repository、ToolExecution 幂等登记，以及 WorkflowExecution 的租户范围创建/读取/状态迁移服务。
- 已通过本地 SQLite 测试的能力以各阶段报告为准；本阶段不代表 PostgreSQL/pgvector 真实迁移或并发行为已经验证。Docker/WSL/PostgreSQL 环境仍未在本阶段启动或连接。
- Milestone 2D.1.1：已实现 ServiceDeskRequest 原始输入持久化及与 WorkflowExecution 的单事务原子关联；同租户幂等键复用既有请求，语义不同则冲突。0003 仅有 SQLite 结构回归和 offline SQL 检查，PostgreSQL 实际迁移和约束行为待专门环境验收。
- Milestone 2D.1.2：已实现严格 Pydantic `AccessIssueUnderstanding`、统一异步 LLM Adapter 接口、Fake 模式、可选 OpenAI SDK 2.x Adapter、超时和错误分类、JSON mode / prompt-only 选项及失败关闭校验。真实 API 未调用；没有 LangGraph、工具或业务 API。
- Milestone 2D.1.3：已实现 LangGraph StateGraph 单 Agent 流程、确定性路由、本地白名单只读服务状态 Mock、ToolExecution 幂等账本重放及 WorkflowExecution CAS 生命周期。没有持久 checkpoint，进程重启恢复尚未实现；无 Ticket 创建、业务 API、RAG、MCP 或审批。
- Milestone 2D.1.4：已实现服务台 POST/GET API、严格请求 schema、显式 IT Support 部门配置、Ticket 幂等 fallback、持久化业务结果、终态重放和短事务原子完成；HTTP 入口延迟 Workflow 终态迁移，由 Completion Service 将 Ticket、Workflow link/state 和结果一起提交。处理中请求不重复启动图；STARTED 账本进入人工对账状态且不会自动重跑。
- 0004 为本阶段新增连续迁移；通过 SQLite migration regression 和 Alembic offline SQL 检查，不代表 PostgreSQL 真实迁移/回滚成功。默认 Fake LLM 和只读状态目录；没有连接真实供应商或 ITSM。
- 未实现：正式 JWT/RBAC、PostgreSQL 实连/并发验证、LangGraph 持久 checkpoint、自动恢复、审批恢复、RAG、MCP、Agent Evaluation、Agent Trace 和完整前端闭环。
- 下一阶段优先建议：审查 2D.1.4，并在安全可用的本地 PostgreSQL 环境恢复后单独验收 0001→0004 migration 与并发幂等；期间可再设计下一项 Agent 质量评估工作，但不把 SQLite 证据外推为 PostgreSQL 结果。

| 阶段 | 目标与模块 | 交付/依赖 | 验收与测试 |
|---|---|---|---|
| A 基础骨架 | FastAPI、设置、日志、Postgres、SQLAlchemy、Alembic、Compose、CI | backend/core, api, infra；无依赖 | 健康检查、迁移空库、配置缺失失败；单测+启动集成 |
| B 身份权限 | users/departments/roles、JWT、RBAC、资源授权 | security/models；A | API越权/部门隔离用例；单测+API集成 |
| C 知识RAG | TXT/MD导入、版本/chunk、embedding接口、BM25/vector/hybrid配置、引用过滤 | rag/services；B | Recall脚本、撤权/删除缓存测试；单测+DB集成 |
| D 工单核心 | ticket规则、状态迁移、评论、分配、SLA、审计、幂等 | tickets/domain；B | 合法/非法迁移、并发version、重复请求；事务集成 |
| E Agent流程 | Pydantic state、LangGraph、模型适配器、检索/只读工具、步数上限 | workflows/tools；C,D | 确定性Mock闭环、模型超时/坏schema；节点集成 |
| F 审批恢复 | approval、interrupt/checkpoint、outbox、执行账本、resume/retry | workflow reliability；E,D | 六类崩溃窗口故障注入；恢复集成/E2E |
| G Eval/Obs | JSONL标注集、评测CLI、OTel spans、trace查询/反馈 | evaluation/observability；E | 重复运行可追踪配置hash，指标报告不伪造；评测回归 |
| H 前端与交付 | 中文控制台、assistant/ticket/approval/knowledge/trace、演示数据、Docker说明 | frontend/docs；API稳定 | Playwright核心闭环、空错加载状态、干净Compose启动 |

V2：企业SSO、复杂多租户、生产级资产/权限变更适配器、异步消息中间件、专用reranker、Langfuse托管集成、HA部署。MVP需单人逐阶段交付，先完成一个纵向场景，避免并行铺满页面。
