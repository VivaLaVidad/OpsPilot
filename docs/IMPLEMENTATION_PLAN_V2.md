# MVP实施计划 V2

每阶段先实现再验证；所有测试数据使用本地/合成资料，真实指标仅从执行报告生成。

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
