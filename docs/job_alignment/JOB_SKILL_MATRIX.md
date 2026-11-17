# 岗位能力与工程证据矩阵

状态：已有=其他参考项目存在源码/文档线索，不代表OpsPilot已有；待补足=OpsPilot尚未实现；最终标准=Stage 3B+验收目标。

| 能力 | 优先岗位 | OpsPilot功能/代码模块（计划） | 测试证据（计划） | 面试讲解重点 | 状态/验收 |
|---|---|---|---|---|---|
| Python/FastAPI/REST | A/B | `backend/api`, schemas/services | API契约/pytest | 分层、错误码、事务 | 既有多个项目线索；待补OpsPilot；OpenAPI+API测试 |
| LangGraph/状态工作流 | A | `workflows/graph`, state | 节点/中断恢复测试 | 为什么图而非单Prompt | OmniEdge/AgentVerse已有；差异在可靠业务闭环；checkpoint重启通过 |
| RAG解析/切分/metadata | A | `rag/ingestion` | 文档解析与版本测试 | 切分与溯源取舍 | 毕设/AgentVerse线索；待企业ACL实现；版本/来源可回查 |
| Embedding/Hybrid/Rerank | A | `rag/retrievers` | 固定检索集消融 | 召回/排序选择与成本 | AgentVerse已有基础实现；OpsPilot待实测；结果脚本可复现 |
| ACL/RBAC | A | `security/policy`, `rag/access` | 跨部门/撤权/注入测试 | 为什么检索前过滤 | 各项目材料覆盖不充分；重点差异；越权集0泄漏 |
| Tool Calling/MCP | A/P1 | `tools/registry`, `mcp_server` | schema/auth/timeout/duplicate协议测试 | MCP边界及信任面 | Project Claw/AgentVerse有MCP线索；OpsPilot待开发；真实客户端协议测试 |
| 工单状态/事务 | A | `tickets/domain` | 状态迁移/并发事务测试 | 领域规则与Agent分离 | 旧项目业务状态机可迁移；本域待补；非法状态不可写 |
| HITL/恢复/幂等 | A | `approvals`, `workflow` | 故障注入/重启恢复 | 工具成功checkpoint失败如何防重 | Claw有幂等线索、OmniEdge报告提HITL；待端到端验证；恢复结果唯一 |
| Eval/Tracing | A | `evaluation`, `observability` | 标注集、回归报告、span验证 | 指标真值、bad case迭代 | AgentVerse有模块源码；OpsPilot待服务台化；脚本输出原始数据 |
| React/TypeScript/SSE | B | `frontend` assistant/ticket/approval/trace | Playwright闭环 | UI怎样反映任务状态 | 旧项目有前端经验线索；OpsPilot待全链路；任务和引用API驱动 |
| Docker/Linux/CI | A/B | `infra`, workflows | compose干净启动/CI | 可复现交付 | 既有项目有部署材料；OpsPilot待实现；文档一条命令启动 |
| PRD/交付 | C | `docs` | 验收清单和演示脚本 | 范围取舍 | OpsPilot设计已完成；进入实现阶段需对照真实功能更新 |

面试证据必须落到具体代码、命令输出和测试报告。计划模块名不代表现有实现。
