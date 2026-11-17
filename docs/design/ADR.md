# 架构决策记录（草案）

## ADR-001：模块化单体
状态：接受。原因：个人开发、低运维成本、事务边界清晰。替代微服务会增加部署与分布式事务复杂度；后台worker仍可独立进程部署。

## ADR-002：PostgreSQL + pgvector
状态：接受。关系权限过滤与向量数据同库便于一致性；不同时使用Qdrant。规模/召回测试若证明不足再评估迁移。

## ADR-003：LangGraph用于可恢复Agent编排
状态：接受但限域。业务事实由领域服务/数据库管理，checkpoint保存控制状态；不把每个CRUD包装成Agent节点。

## ADR-004：默认单Agent + 确定性工具
状态：接受。任务是受控服务流程，不需要Agent互相协商；减少不可预测性和评测成本。

## ADR-005：权限过滤前置且复核
状态：接受。检索前按服务端主体构建ACL过滤，生成前重查版本/权限；Prompt不承担授权。

## ADR-006：MVP采用OpenTelemetry SDK，外部Trace UI可选
状态：接受。避免强制增加托管/自托管服务；UI需求稳定后可接Langfuse OTLP。

## ADR-007：Redis延期
状态：接受。初期单机Postgres约束、outbox和限流足够；只有多worker租约/高频缓存需要时引入。

## ADR-008：前端候选调整为React + Vite
状态：Stage 3A建议接受，Stage 3B启动时确认。OpsPilot是登录后的企业控制台，不需要SEO/SSR；Vite开发与静态部署更简单，React/TypeScript仍匹配AI全栈岗位。第二阶段提出Next.js但尚无实际前端源码，切换成本目前很低。若后续确定需要服务端渲染或Next.js现有实现成本显著，则重新评估。MCP作为P1工程增强但安排真实协议演示；Reranker是否P0必需由标注集收益和运维成本决定。
