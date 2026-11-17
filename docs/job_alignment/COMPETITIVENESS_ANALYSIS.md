# OpsPilot 求职竞争力与差异化分析

## 重叠与互补
| 项目 | 主要既有能力线索 | OpsPilot避免重复 | 互补证据 |
|---|---|---|---|
| Project Claw | FastAPI/通信、Agent工作流、MCP/工具、幂等组件线索 | 不做询价/自动回复/边缘信令 | 工单业务规则、知识ACL、持久化审批故障恢复 |
| OmniEdge | LangGraph多节点、业务自动化、pgvector和HITL报告 | 不做贸易撮合/采购/议价 | 服务台权限过滤、可测RAG、审批执行账本 |
| Hybrid Planner/毕业设计近似资料 | 传统算法与LLM分层、缓存降级、TF-IDF | 不做路线规划 | 企业文档检索、引用与权限治理 |
| AgentVerse | 多Agent、MCP、Hybrid RAG、评测与本地追踪源码线索 | 不再造多Agent沙盘或泛用RAG展示 | 面向IT工单的任务成功、权限和恢复全链路实测 |

## 独特竞争优势
重点展示权限过滤不是Prompt约束；审批暂停后跨进程恢复；幂等账本覆盖副作用不确定窗口；RAG与Agent评测有固定数据集、脚本和原始报告；前端可追踪引用、工单、审批、工具调用和trace。上述是目标优势，必须Stage 3B-F实现后才能对外宣称。

## 值得实现
认证/RBAC、知识ACL与文档版本、Vector/BM25/Hybrid可比策略、引用校验、工单事务状态机、单Agent LangGraph、真实checkpoint、审批CAS、执行账本/幂等、MCP真实协议服务、固定评测集、OTel trace及中文控制台。

## 暂缓或删除的技术堆砌
P0先完成业务闭环；不做Multi-Agent/A2A、知识图谱、长期记忆、Kafka/Celery（除非验证数据库worker不足）、Redis缓存集群、Qdrant+pgvector双库、复杂多租户计费、生产权限变更。Reranker和多模型路由按评测或岗位证据确定，不因关键词提前引入。

## MVP排序
招聘价值优先级：可靠RAG权限与引用、工作流/审批恢复、工单/工具执行、测试评测、工程部署、完整界面。每项须结合难度和验证能力渐进交付；若个人开发周期受限，先支持MD/TXT和模拟只读/授权工具，不削减权限/恢复测试。
