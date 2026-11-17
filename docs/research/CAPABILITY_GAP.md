# 能力差距矩阵（复核版）

依据现存报告与源码抽样；非旧项目完整审计。

| 项目 | 当前证据与覆盖 | 待验证 | OpsPilot差异方向 |
|---|---|---|---|
| OmniEdge / TradeStealth_Core | `docs/project_technical_report.md`描述LangGraph、业务自动化、pgvector、HITL；`src/agents/workflow_graph.py`为询盘工作流代码 | 完整测试、审批恢复和权限实现效果未复跑 | 内部IT工单生命周期、部门知识授权、可复现Agent评测 |
| Project Claw | `agent_workflow.py`异步工作流；`idempotency_store.py`基于RedisStore的幂等存储 | 真实部署与并发一致性未验证 | 工单事务与审批恢复的一致性、知识访问治理 |
| Hybrid Planner | `THESIS_SYSTEM_BRIEF.zh.md`描述传统规划+LLM增值、缓存降级；`rag_engine.py`为TF-IDF检索 | 独立Hybrid Planner仓库未定位 | 企业知识检索实验、来源引用、部门隔离 |
| AgentVerse | `src/rag/retrieval.py`有Dense/BM25/RRF/重排实现；`src/eval/metrics.py`、`src/observability/tracer.py`有评测/本地追踪代码 | 指标是否适合服务台、整体测试结果未复跑 | 服务台黄金集、在线Trace、工具和恢复指标的端到端证据 |
| 智慧矿山资料 | 简历和研究资料展示行业数据整理及交付 | 不推断其产品代码能力 | 仅借鉴交付规范，不复刻业务域 |

定位：差异不在多Agent、基础RAG或MCP，而在可验证的“身份与知识授权→有引用诊断→规则化工单→审批中断/恢复→审计与评测”闭环。
