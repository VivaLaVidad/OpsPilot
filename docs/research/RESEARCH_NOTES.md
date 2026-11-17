# 项目调研记录

## 范围

- `[其他项目目录 A]`
- `[其他项目目录 B]`
- `[其他项目目录 C]`
- `[其他项目目录 D]`
- `[其他项目目录 E]`
- `[其他项目目录 F]`
- `[其他项目目录 G]`

## 已查看

- 简历材料中的 AgentVerse、云端信令塔与边缘协同描述。
- 毕业设计技术提纲及 `rag_engine.py` 的 TF-IDF 检索实现。
- OmniEdge 技术报告及 TradeStealth_Core 源文件清单。
- Project Claw 概览、README 与 `agent_workflow.py`。
- AgentVerse README、`src/agent/graph.py`、`src/rag/retrieval.py`、`src/eval/metrics.py`、`src/observability/tracer.py`。
- `[本地 Agent 配置文件]` 的工程约定。

## 初步判断

既有材料在 Agent 编排、工具、多 Agent、RAG 基础、业务自动化和规划融合方面已有较多实践。OpsPilot 应把工程深度投入数据权限边界、工单规则事务、可中断恢复、检索离线评测和可观测性闭环。

## 待核实

- 三个既有项目的完整测试结果和运行状态未复跑。
- Hybrid Planner 是否对应毕业设计仓库中的独立子项目尚未确认。
- `5G_Mine_Upgrade` 与 `smart_mine_demo_suite` 尚未逐项源码审阅，仅作为行业数据和演示交付背景。
- 本阶段没有对任何项目性能、准确率或生产可用性作验证声明。
