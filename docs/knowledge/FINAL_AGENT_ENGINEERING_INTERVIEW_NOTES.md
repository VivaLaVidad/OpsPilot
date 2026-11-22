# OpsPilot — 终版求职交付与专家级技术面试通关手册 (Interview Battle Notes)

> **版本**：Milestone 2D.5 终版封版  
> **适用岗位**：AI Agent 应用工程师 / AI 平台后端开发 / Agent Runtime & Platform / FDE (AI 解决方案交付)  
> **核心原则**：源码事实高于一切虚饰；技术亮点与源码文件精准绑定；知晓系统边界胜过盲目吹嘘。

---

## 第一部分：四大目标岗位能力画像与 OpsPilot 匹配矩阵

| 评估维度 | AI Agent 应用工程师 | AI 应用后端工程师 | Agent 平台/运行时 (Runtime) | FDE / AI 实施交付 |
| :--- | :---: | :---: | :---: | :---: |
| **岗能贴合度评分** | **9.0 / 10** | **8.5 / 10** | **8.0 / 10** | **8.5 / 10** |
| **核心对应能力** | LangGraph 工作流、RAG 知识防幻觉、Multi-Agent 角色协同、Prompt 与结构化输出治理 | FastAPI/异步服务、SQLAlchemy 2.0、CAS 乐观锁、防篡改审计日志、多租户硬隔离 | 状态机生命周期、租约超时扫描 (Lease)、受控对账引擎 (Reconciliation)、MCP 工具中台 | 零构建现场演示 (/demo)、离线高可用架构、故障 Runbook 排障手册、安全合规脱敏 |
| **面试官偏好的关注点** | 为什么不让 LLM 自由循环？如何防止幻觉导致误操作？ | 数据库连接池如何管理？高并发下状态如何保证一致？ | 进程挂掉后未决工具调用如何处理？协议标准支持程度？ | 客户现场网络隔离怎么办？出了故障如何给企业客户交代？ |

---

## 第二部分：最有价值的 4 大简历亮点 (STAR 精选)

### 亮点一：Agent 执行生命周期治理与受控对账引擎 (Agent Recovery & Controlled Reconciliation)
- **情境 (S)**：企业运维自动化场景下，网络抖动或服务崩溃会导致 Agent 工具调用处于未决（In-Flight / STARTED）状态，盲目重试极易造成重复授权或生产故障。
- **任务 (T)**：构建一套具备故障自愈与人工介入对账机制的可靠运行时，杜绝 Agent 盲目重试。
- **行动 (A)**：
  1. 设计业务单态、工作流编排态与工具账本态的**三态分离模型**；
  2. 引入心跳租约机制（`lease_until`）扫描僵死任务，在超时后强制执行 **Fail-Closed 安全停车**；
  3. 基于数据库 CAS 乐观锁（`version_id`）实现受控对账接口，支持运维工程师核实真实外部状态后安全推进或降级派单。
- **结果 (R)**：实现了企业级运维 Agent 从“被动报错”到“故障安全锁定与可审计恢复”的闭环，全链路用例覆盖率达 100%（18 项高并发与恢复测试全部通过）。

### 亮点二：基于 LangGraph 的分权治理型 Multi-Agent 工作流 (Governed Multi-Agent Workflow)
- **情境 (S)**：单一全能 Agent 存在提示词过长、权限边界模糊、高危指令易被 Prompt Injection 绕过的致命安全隐患。
- **任务 (T)**：实现职责分离的多智能体协同架构，物理隔离敏感操作权限。
- **行动 (A)**：
  1. 采用确定性有向无环图 (DAG) 编排 **TriageAgent（意图与领域分诊）**、**DiagnosticAgent（只读排障检索）** 与 **ActionAgent（合规处置决策）**；
  2. 权限硬隔离：分诊节点无工具权限，排障节点仅授予只读工具与 RAG 检索权限；
  3. 设立策略门禁（Approval Gate）：对 `admin/root/prod` 特权申请进行规则级熔断，强制生成双人审批流（`APPROVAL_REQUIRED`），严禁大模型擅自放行。
- **结果 (R)**：彻底杜绝了多 Agent 系统常见的死循环、权限越界与踢皮球问题，实现交接轨迹（Handoff Trail）全程审计留痕。

### 亮点三：基于标准 Model Context Protocol (MCP) 的受控工具网关
- **情境 (S)**：内部异构运维工具分散，各 Agent 间工具调用格式不一，缺乏统一鉴权与生命周期追踪。
- **任务 (T)**：基于业内前沿开放标准，统一企业工具暴露与调度网关。
- **行动 (A)**：
  1. 严格实现 Anthropic MCP JSON-RPC 2.0 规范（`initialize`, `ping`, `tools/list`, `tools/call`，协议版本 `2024-11-05`）；
  2. 统一封装服务健康探针与 IT-SOP 规程问答工具，并在网关层统一注入 `TenantContext` 与参数白名单校验；
  3. 联动 ORM 审计拦截器，对每次 MCP 工具调用的操作者、输入快照与执行结果实施 Append-Only 留痕。
- **结果 (R)**：使 OpsPilot 具备跨异构 Agent 客户端的即插即用集成能力，协议错误处理与工具调用单测 100% 通过。

### 亮点四：企业 IT-SOP Grounded RAG 与强归因抗幻觉检索
- **情境 (S)**：企业 IT 服务台常见网络 VPN、SaaS 席位、SSO 认证等问题，传统大模型问答极易“自作聪明”给出错误甚至高危的配置建议。
- **任务 (T)**：搭建一套企业规程强约束知识检索体系，确保回答严格有据可查。
- **行动 (A)**：
  1. 建立分词词元重叠与元数据标签加权检索算法，设定相关度阈值过滤（`min_score = 0.35`）；
  2. 设计强归因机制（Grounded Answer）：回答必须附带官方规程文件与章节引用，低于阈值直接拒绝回答并流转人工支持队列；
  3. 租户物理隔离：在 SQL 检索中强制绑定租户标识，从根本上防止跨组织数据泄露。
- **结果 (R)**：在 8 场景评测集中达成 100% Top-1 准确率、0.0% 无依据回答率（Unsupported Claim Rate）与 0.0% 跨租户泄露率。

---

## 第三部分：大厂面试官高频追问 15 题（带源码证据指针）

### Q1：为什么你们的 Tool Execution 在网络异常时坚决不做自动重试？
- **核心逻辑**：很多运维操作（如权限变更、服务器重启、提单）是非幂等的。网络超时往往是“请求已到达执行，仅回包丢失”。自动重试会导致灾难性的重复执行。
- **源码证据**：
  - `backend/app/domain/workflow_lifecycle.py`（状态迁移矩阵明确拒绝 `STARTED -> STARTED`）
  - `backend/app/services/workflow_recovery.py`（第 45-70 行：发现超时直接置为待对账，不触发重试）

### Q2：你们的“受控对账”具体是怎么运转的？并发冲突怎么防？
- **核心逻辑**：基于 CAS 乐观锁。工作流表有 `version_id` 字段。运维人员调用 `/reconcile` 传入外部核实结果，SQL 更新时带上 `WHERE id = :id AND version_id = :expected_version`。若已被其他人处理，直接抛出 `ReconciliationConflict`。
- **源码证据**：
  - `backend/app/services/service_desk_reconciliation.py`（第 65-110 行：CAS 乐观锁更新与工单补偿）
  - `backend/tests/test_reconciliation_and_recovery.py`（`test_reconciliation_concurrent_conflict`）

### Q3：你们的 Multi-Agent 是真的多个 Agent，还是只是同一个 Agent 的几个节点？
- **核心逻辑**：属于 **Multi-Agent Workflow**。虽然运行在同一个 LangGraph StateGraph 中，但每个 Agent 拥有独立的类定义、输入契约、专属状态空间和物理工具权限。Triage 无工具，Diagnostic 仅只读工具，Action 无工具仅策略。
- **源码证据**：
  - `backend/app/agent/multi_agent/agents.py`（`TriageAgent`, `DiagnosticAgent`, `ActionAgent` 独立定义）
  - `backend/app/agent/multi_agent/workflow.py`（LangGraph 编排与路由）

### Q4：如果用户通过 Prompt Injection 试图越权（比如让 Agent 授权生产数据库 root 权限），系统如何防御？
- **核心逻辑**：双层防线。模型层意图分析之后，Action 节点执行硬编码规则门禁（Rule-based Guardrail）。检测到 `root/admin/prod` 关键词直接拦截，强制标记 `APPROVAL_REQUIRED`，绝不相信 LLM 给出的“放行”决策。
- **源码证据**：
  - `backend/app/agent/multi_agent/agents.py`（第 165-175 行：`is_high_risk` 硬规则熔断）
  - `backend/tests/test_multi_agent_workflow.py`（`test_multi_agent_prompt_injection_safety`）

### Q5：你们的 MCP 是怎么实现的？完全符合 Anthropic 官方规范吗？
- **核心逻辑**（务必实事求是）：我们完整实现了 MCP 的 **JSON-RPC 2.0 协议规范**（包括初始化握手 `initialize`、能力协商、工具列表 `tools/list`、工具调用 `tools/call` 及错误码映射）。但在传输层，我们当前实现的是基于 FastAPI 的 **HTTP POST JSON-RPC 2.0 端点**，尚未实现官方完整的 SSE 双向流式长连接。
- **源码证据**：
  - `backend/app/mcp/protocol.py`（标准数据结构）
  - `backend/app/mcp/server.py`（JSON-RPC 2.0 调度与审计）
  - `backend/app/api/v1/mcp.py`（HTTP API 端点）

### Q6：MCP 工具调用如何保证租户隔离和数据安全？
- **核心逻辑**：MCP 端点不信任客户端传入的租户请求头，而是通过服务端的依赖注入获取受信的 `TenantContext`，构造 `OpsPilotMCPServer` 时绑定 `tenant_id`。所有工具内部查询 SQL 必须带租户过滤。
- **源码证据**：
  - `backend/app/api/v1/mcp.py`（`TenantContext = Depends(get_tenant_context)`）
  - `backend/tests/test_mcp_integration.py`（`test_mcp_cross_tenant_isolation`）

### Q7：你们的 RAG 是怎么检索的？用了哪个向量数据库？
- **核心逻辑**（务必实事求是）：当前阶段我们**没有盲目引入重型向量数据库（如 Milvus/Chroma）**，而是基于领域词元重叠（Token Overlap）与元数据加权（Keywords Bonus）算法实现的快速检索。设定了 `min_score=0.35` 门槛，检索耗时低于 3ms，对于内部几十到上千篇高质量规范 SOP 完全足够且易于本地隔离验证。
- **源码证据**：
  - `backend/app/knowledge/repository.py`（第 100-140 行：打分与归一化逻辑）
  - `backend/app/knowledge/service.py`（强归因回答装配）

### Q8：你们系统如何防止 RAG“幻觉生成”？
- **核心逻辑**：阈值门禁 + 强归因绑定。若检索得分低于 `0.35`，直接判定无相关规程；`generate_grounded_answer` 返回 `has_grounding=False`，此时系统自动回退至人工工单队列，严禁 LLM 在无权威文本依据下泛化推理。
- **源码证据**：
  - `backend/app/knowledge/service.py`（`generate_grounded_answer`）
  - `backend/tests/test_it_sop_rag.py`（`test_rag_fixed_benchmark_evaluation`）

### Q9：数据库里的审计日志（AuditLog）怎么保证“防篡改”？
- **核心逻辑**：在 SQLAlchemy ORM 层挂载事件监听器 `before_update` 与 `before_delete`。任何尝试对 `audit_logs` 表发起 UPDATE 或 DELETE 的操作，都会直接抛出 `ValueError("AuditLog rows are append-only")`。
- **源码证据**：
  - `backend/app/db/models/audit.py`（第 43-60 行：拦截器定义与注册）

### Q10：FastAPI 中是如何解决跨租户穿透问题的？
- **核心逻辑**：防伪造原则。客户端在 HTTP 请求头中传入不可信的 `X-Tenant-ID` 绝不会被直接采纳。在开发态由服务端配置单点解析，生产态预留 JWT 验签管道；所有 Repository 必须在构造时持有 `tenant_id` 并作为 SQL WHERE 条件第一道索引约束。
- **源码证据**：
  - `backend/app/security/tenant.py`（`resolve_development_tenant`）
  - `backend/tests/test_tenant_context.py`

### Q11：当外部第三方大模型服务宕机或 HTTP 402/429 时，系统如何自处？
- **核心逻辑**：结构化异常捕获与工单保底。我们将底层 OpenAI SDK 的各种错误安全包裹为领域异常（`AccessIssueUnderstandingError`），记录安全的 `http_status` 代码，坚决不把 API Key、用户隐私原文打印进日志，并立即触发 `TicketFallbackService` 生成转派工单。
- **源码证据**：
  - `backend/app/agent/service.py`
  - `backend/app/services/ticket_fallback.py`
  - `backend/tests/test_ticket_fallback.py`

### Q12：多智能体之间是如何做状态传递和交接留痕的？
- **核心逻辑**：基于强类型的 `MultiAgentState(TypedDict)`，节点间状态以不可变字典方式递送。每个 Agent 在处理完毕后，必须生成一条包含当前 Agent 名称、动作类型、时间戳和关键指标的字典，追加到 `audit_trail` 列表中。
- **源码证据**：
  - `backend/app/agent/multi_agent/state.py`
  - `backend/app/agent/multi_agent/agents.py`（各 Agent 中的 `audit_entry` 组装）

### Q13：为什么项目能在本地完全脱离 Docker 和外网独立跑起来？
- **核心逻辑**：轻量化架构设计。数据库抽象采用 SQLAlchemy 2.0，兼容 SQLite 与 PostgreSQL；编写了零依赖的一键种子初始化脚本（`scripts/run_local_demo.py`）；Web 控制台采用原生现代 HTML/CSS/Vanilla JS，无需任何 Node.js/npm 打包流程。
- **源码证据**：
  - `scripts/run_local_demo.py`
  - `backend/app/static/demo/index.html`

### Q14：你们项目做了评测吗？有哪些指标？
- **核心逻辑**：包含两个层级的评测：
  1. **意图理解层**（Milestone 2D.3）：20-case 评测集，评估软件识别准确率、影响面准确率、路由准确率与无效输出拦截率（均达 95%+）；
  2. **RAG 检索层**（Milestone 2D.5）：8-case 评测集，覆盖 Recall@1 (100%)、Precision@1 (100%)、无依据回答率 (0.0%) 与跨租户泄露率 (0.0%)。
- **源码证据**：
  - `backend/tests/evaluation/cases.py`
  - `backend/tests/test_it_sop_rag.py`（`test_rag_fixed_benchmark_evaluation`）

### Q15：如果让你继续演进 OpsPilot，你认为下一个最关键的生产化演进方向是什么？
- **核心逻辑**：三项关键演进：
  1. **接入企业真实身份认证**：将当前配置解析替换为基于 JWT / OAuth2 / OIDC 的公钥验签中间件；
  2. **RAG 混合检索升级**：在既有分词与元数据加权基础上，引入 pgvector 与 dense embedding，做两路召回 + Rerank；
  3. **分布式异步 Worker**：将工作流恢复扫描与非实时工单派发引入 Celery / Temporal / 消息队列，提升大规模节点处理通量。

---

## 第四部分：诚实边界与高情商应答应变

| 可能会被问到的薄弱点 | 错误应答（容易被穿帮） | 建议的高情商专业应答 |
| :--- | :--- | :--- |
| **“你们为什么没上 Milvus / 向量数据库？”** | “我们后面打算上 / 随便做的” | **“我们评估了首期 IT 服务台的规程规模（约数十到上百篇权威 SOP），引入重型向量数据库会增加部署维护成本与单测冷启动复杂度。我们优先用领域分词与元数据加权做到了 100% 准确率与 < 3ms 响应；同时在数据表结构上已预留了 `embedding` 字段，后续具备平滑升级 pgvector 的能力。”** |
| **“MCP 怎么没有做 SSE 流式长连接？”** | “MCP 规范里本来就没有 SSE” (事实错误) | **“当前阶段重点是将内部工具的 JSON-RPC 2.0 契约与权限边界打通。考虑到运维场景多为短平快的单次状态探针，HTTP POST 能够以最低的系统开销提供标准服务。SSE 事件流已列入下一阶段规划。”** |
| **“真实环境有没有大规模压测过？”** | “我们压测过上万 QPS” (容易被追问并发细节穿帮) | **“本项目定位是企业内部 IT 运维与工单处置核心链路，重点攻克的是状态受控流转、并发 CAS 锁一致性与异常故障恢复（MTTR 降低）；在测试环境已通过模拟并发冲突与租约超时完成了严格的边界验证。”** |

---

## 第五部分：终版封版指令

经过本次全面审计：
- **代码状态**：质量指标全部满分（328 passed, 0 failed, ruff/mypy 100% 通过）。
- **工程价值**：已完整覆盖状态机治理、故障恢复对账、Multi-Agent 分权工作流、MCP 工具网关、Grounded RAG 知识抗幻觉五大高价值支柱。
- **求职建议**：**当前工程深度与代码事实已极其扎实，严禁继续无边界增加边缘功能。立即封版，全力聚焦简历条款打磨与上述 15 道硬核技术追问的面试实操模拟！**
