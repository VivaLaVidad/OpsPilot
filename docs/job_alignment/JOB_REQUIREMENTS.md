# 中国 AI Agent 岗位要求调研（Stage 3A）

调研日期：2026-11-16。用户此前提及的岗位截图当前未在可访问目录中找到，因此不声称已覆盖截图原文。本文件使用当前可访问的公开岗位样本，样本用于能力画像而非全市场统计；具体招聘信息会变化。

## 公开岗位样本

| 岗位样本 | 可见要求原文摘录 | 对 OpsPilot 的意义 |
|---|---|---|
| 美团 AI应用开发工程师应届 | “基于大模型API、RAG、工具调用、工作流编排…构建可用、稳定、可迭代的AI应用”；要求接口、数据处理、效果监控；了解Prompt/RAG/Function Calling/Agent/Embedding/MCP | 应届岗位突出工程基础、业务落地与迭代，不应只展示框架 |
| 清华能源互联网研究院 AI Agent 开发工程师 | 文档解析、切分、Embedding、向量/关键词/混合检索、重排、引用与评测；Python、LangGraph、MCP工具权限/超时/错误 | RAG链路和工具治理需能从数据到测试完整讲解 |
| Randstad 发布的 AI Agent 工程师 | Agent运行时、规划/记忆/工具/RAG、多Agent、评估回归；LangGraph/LangSmith；可观测、可评估、可迭代 | 运维与迭代证据有招聘价值；本项目无需重复复杂多Agent |
| 百融智能 Python开发（AI Agent平台） | Agent loop、状态管理、RAG/知识管理、Agent评估与回归、MCP/上下文工程 | 状态管理、回归和运行时可靠性应成为差异项 |
| 国家大学生就业服务平台 AI Agent（生命科学方向） | Python、FastAPI/MCP、Agent框架；数据解析、知识管道和工具封装 | 应届岗位重视可交付的数据/工具链，而非只会Prompt |

来源：[美团招聘](https://zhaopin.meituan.com/web/position/detail?highlightType=campus&jobShareType=1&jobUnionId=4694862735)、[清华能源互联网创新研究院](https://www.eiri.tsinghua.edu.cn/rczp/qzzp/101db12e767447b58224aff714ce4b1c.htm)、[Randstad](https://www.randstad.cn/jobs/ai-agent-gong-cheng-shi_beijing_90M0153618_20121_CN/)、[百融智能](https://www.brgroup.com/careers/jobs/003c7834-9b25-4013-8e19-e8e43e9f6399?functionId=53819&recruitmentType=social)、[国家大学生就业服务平台](https://www.ncss.cn/student/jobs/PG6w5J6grR1cHjf2cf7ViV/detail.html)。岗位职责与经验要求受发布日期、招聘阶段和职级影响，使用前应重新核验。

## 岗位能力层级

### A 核心求职目标
AI Agent工程师、AI应用后端、大模型应用开发：Python、FastAPI/REST、数据库/SQL、RAG完整链路、结构化输出和Tool Calling、LangGraph状态工作流、上下文工程、异步任务、超时重试幂等、权限安全、测试/部署、Evaluation/Tracing和成本延迟分析。MCP、Redis、重排器是有实际用例时的加分项。

### B 兼容求职目标
AI全栈、AI管培：在A基础上展示React/TypeScript产品界面、流式任务状态、API联调，以及需求拆解、业务流程、跨层交付。不要为了技能面堆满前端页面，UI围绕服务闭环构建。

### C 辅助求职目标
AI产品/项目交付：PRD、用户故事、流程、优先级、指标、风险、验收与反馈闭环。医疗信息化等多年经验职位不作为目标，不包装行业资历。

## 必备/优先/加分归纳
- 必备：扎实Python和软件工程、API/数据库、LLM API应用、RAG/工具/工作流的业务落地、测试和问题排查。
- 优先：LangGraph、可恢复状态、Hybrid Retrieval、引用溯源、权限控制、稳定性和效果回归。
- 加分：MCP Server/Client、Reranker、OpenTelemetry/Langfuse、成本监控、React全栈、国内模型适配。

不同岗位差异：应用后端更重接口、数据和稳定性；Agent岗位更重状态/工具/评估；全栈更重交互和联调；产品/交付更重需求与指标。算法研究、模型训练、多Agent协作不作为本项目主轴。
