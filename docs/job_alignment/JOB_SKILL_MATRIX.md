# 岗位能力与工程证据矩阵

状态口径：既有项目线索不代表 OpsPilot 已实现。只有当前 OpsPilot 代码和测试均可核验的能力才标为“已实现/已测”；真实 PostgreSQL、正式认证和未完成的 Agent 功能单独标注，不以计划模块名代替交付证据。

| 能力 | 优先岗位 | OpsPilot功能/代码模块（计划） | 测试证据（计划） | 面试讲解重点 | 状态/验收 |
|---|---|---|---|---|---|
| Python/FastAPI/REST | A/B | `backend/app/main.py`, `backend/app/db/session.py`, `backend/app/services/workflow_execution.py` | 配置、服务与错误映射 pytest | 分层、错误码、事务 | OpsPilot 基础设施与 WorkflowExecution Service 已实现并有 SQLite 测试；业务 HTTP API 未实现 |
| LangGraph/状态工作流 | A | 未来 `workflows/graph`, 当前 `backend/app/services/workflow_execution.py` | 本阶段状态迁移 pytest；未来节点/中断恢复测试 | 为什么图而非单Prompt | WorkflowExecution 生命周期已实现；LangGraph 编排、checkpoint 恢复均未实现 |
| RAG解析/切分/metadata | A | `rag/ingestion` | 文档解析与版本测试 | 切分与溯源取舍 | 毕设/AgentVerse线索；待企业ACL实现；版本/来源可回查 |
| Embedding/Hybrid/Rerank | A | `rag/retrievers` | 固定检索集消融 | 召回/排序选择与成本 | AgentVerse已有基础实现；OpsPilot待实测；结果脚本可复现 |
| ACL/RBAC | A | 当前 TenantContext/tenant-scoped repositories；未来 `security/policy`, `rag/access` | 跨租户隔离测试；正式撤权/注入测试待补 | 为什么检索前过滤 | 开发租户上下文和部分 Repository 租户过滤已实现；JWT、RBAC、完整 ACL 未实现 |
| Tool Calling/MCP | A/P1 | `backend/app/services/tool_execution.py`, `backend/app/repositories/tool_execution.py`；未来 `mcp_server` | 幂等账本 pytest；协议/auth/timeout 测试待补 | MCP边界及信任面 | ToolExecution 记录服务已实现；Agent 工具调用闭环和 MCP Server/Client 未实现 |
| 工单状态/事务 | A | `backend/app/db/models/tickets.py`；当前 Workflow 服务 | 模型约束测试、Workflow 状态迁移 pytest | 领域规则与Agent分离 | 工单模型已存在但 Ticket Service/API 与工单生命周期未实现；Workflow 生命周期已测 |
| HITL/恢复/幂等 | A | `backend/app/services/workflow_execution.py`, `backend/app/services/tool_execution.py` | Workflow/Tool 幂等和状态测试；审批故障恢复待补 | 工具成功checkpoint失败如何防重 | 两类执行记录服务与受限状态迁移已实现；审批流程、恢复执行和端到端 HITL 未实现 |
| Eval/Tracing | A | `evaluation`, `observability` | 标注集、回归报告、span验证 | 指标真值、bad case迭代 | AgentVerse有模块源码；OpsPilot待服务台化；脚本输出原始数据 |
| React/TypeScript/SSE | B | `frontend` assistant/ticket/approval/trace | Playwright闭环 | UI怎样反映任务状态 | 旧项目有前端经验线索；OpsPilot待全链路；任务和引用API驱动 |
| Docker/Linux/CI | A/B | `docker-compose.yml`, `.github/workflows` | Compose/CI 实际运行验收待补 | 可复现交付 | 配置/文档存在；本轮未启动 Docker，不能声称部署验证通过 |
| PRD/交付 | C | `docs` | 验收清单和演示脚本 | 范围取舍 | OpsPilot设计已完成；进入实现阶段需对照真实功能更新 |

面试证据必须落到具体代码、命令输出和测试报告。计划模块名不代表现有实现。
