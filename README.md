# OpsPilot

Enterprise AI Service Desk Agent：面向企业内部 IT 服务台的智能任务处理平台。

当前进度：阶段一调研与阶段二产品/系统设计已完成；正式业务功能尚未开始开发。

## 数据库配置边界

`.env.example` 和 Docker Compose 中的 `opspilot_dev` 账号仅供本机开发/演示。`APP_ENV=production` 时必须显式设置 `DATABASE_URL`，并且配置不能使用该开发密码；生产配置错误会在 Settings 初始化时拒绝启动。不要将本地 `.env` 或真实凭据提交到 Git。

## 文档入口

- [阶段一能力差距矩阵](docs/research/CAPABILITY_GAP.md)
- [产品需求 PRD](docs/product/PRD.md)
- [系统架构](docs/design/SYSTEM_ARCHITECTURE.md)
- [Agent 工作流](docs/design/AGENT_DESIGN.md)
- [安全与知识治理](docs/design/SECURITY_AND_KNOWLEDGE.md)
- [数据库设计](docs/design/DATABASE_DESIGN.md)
- [API 设计](docs/design/API_DESIGN.md)
- [评测与可观测性](docs/design/EVALUATION_AND_OBSERVABILITY.md)
- [MVP 实施计划](docs/IMPLEMENTATION_PLAN_V2.md)
- [设计审查](docs/design/DESIGN_REVIEW.md)
- [阶段二验收报告](docs/PHASE2_COMPLETION_REPORT.md)
- [Stage 3A 中国岗位需求](docs/job_alignment/JOB_REQUIREMENTS.md)
- [岗位能力矩阵](docs/job_alignment/JOB_SKILL_MATRIX.md)
- [竞争力分析](docs/job_alignment/COMPETITIVENESS_ANALYSIS.md)
- [产品范围](docs/job_alignment/PRODUCT_SCOPE.md)
- [MVP验收标准](docs/job_alignment/MVP_ACCEPTANCE.md)
- [技术栈决策](docs/job_alignment/TECH_STACK_DECISIONS.md)
- [Stage 3A 完成报告](docs/job_alignment/STAGE_3A_REPORT.md)
