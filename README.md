# OpsPilot

<div align="center">

<h3>面向企业 IT 运维的受控 AI Service Desk Agent 系统</h3>

<p>
  <strong>基于 LangGraph 状态机编排 · 四态工具执行台账 · CAS 乐观并发 · Fail-Closed 人工对账 · MCP (JSON-RPC 2.0) 协议</strong>
</p>

[![CI](https://github.com/VivaLaVidad/OpsPilot/actions/workflows/ci.yml/badge.svg)](https://github.com/VivaLaVidad/OpsPilot/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.12-blue.svg?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/Orchestration-LangGraph-orange.svg)](https://langchain-ai.github.io/langgraph/)
[![SQLAlchemy](https://img.shields.io/badge/ORM-SQLAlchemy%202.0-red.svg)](https://www.sqlalchemy.org/)
[![Tests](https://img.shields.io/badge/Pytest-328%20Passed%20%7C%2017%20Skipped-success.svg)](https://docs.pytest.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

<p>
<strong>架构与安全文档</strong>：<a href="ARCHITECTURE.md">ARCHITECTURE.md</a> · <a href="SECURITY.md">SECURITY.md</a> · <a href="CONTRIBUTING.md">CONTRIBUTING.md</a>
</p>
</div>

---

## 📌 项目背景与定位

在大模型落地企业 IT 运维（Service Desk）场景中，直接依赖 LLM 自主调用工具面临三大工业级难题：
1. **越权执行与提示词注入（Prompt Injection）**：单纯依靠 System Prompt 无法阻断恶意注入或幻觉触发高危运维操作（如误重启集群、删库或篡改路由）。
2. **薛定谔超时与盲目重试（In-Doubt State）**：外部网络调用超时并不代表下游未执行。若 Agent 进行无状态自动重试，极易造成重复扣费、重复重启或状态撕裂。
3. **并发冲突与状态不一致**：多节点并发处理工单时，缺乏锁机制会导致脏写与丢失更新。

**OpsPilot** 致力于构建一套**“防御性优先、状态确定、全链路可审计”**的受控 AI Agent 运行时基础设施，在提供智能化诊断与答复的同时，将敏感操作严格约束在受控工程边界内。

---

## 🌟 核心架构与工程亮点

```
                      +---------------------------------------+
                      |       User Request / Webhook          |
                      +---------------------------------------+
                                          | (Idempotency-Key)
                                          v
+-----------------------------------------------------------------------------------+
|                            OpsPilot LangGraph Engine                              |
|                                                                                   |
|  +--------------------+         +---------------------+        +---------------+  |
|  |    Triage Node     | ------> |   Diagnostic Node   | -----> |  Action Node  |  |
|  |  (意图识别与分流)    |         | (只读白名单工具调用)  |        |  (HITL人机审批) |  |
|  +--------------------+         +---------------------+        +---------------+  |
|            |                               |                           |          |
+------------|-------------------------------|---------------------------|----------+
             |                               v                           v
             |               +-------------------------------+           |
             |               |   HTTP JSON-RPC 2.0 Server    |           |
             |               |  - initialize / ping          |           |
             |               |  - tools/list / tools/call    |           |
             |               +-------------------------------+           |
             v                                                           v
+-----------------------------------------------------------------------------------+
|                         Enterprise Reliability Infrastructure                     |
|                                                                                   |
|  +---------------------------+   +----------------------+   +------------------+  |
|  |    ToolExecutionLedger    |   |    CAS Optimistic    |   |   Fail-Closed    |  |
|  | (STARTED/SUCCEED/FAIL/UNK)|   |  Concurrency Control |   |  Reconciliation  |  |
|  +---------------------------+   +----------------------+   +------------------+  |
|  +---------------------------+   +----------------------+   +------------------+  |
|  |   Token Overlap IT-SOP    |   |  Append-Only Audit   |   | Multi-Tenant Row |  |
|  |   Citation Grounding      |   |  ORM Event Listener  |   | Level Isolation  |  |
|  +---------------------------+   +----------------------+   +------------------+  |
+-----------------------------------------------------------------------------------+
```

### 1. 多角色分权治理与代码层白名单
- 基于 **LangGraph** 构建 Triage（分诊分类）、Diagnostic（故障诊断）、Action（运维执行）三节点工作流。
- 坚持**纵深防御**原则：在代码层为诊断节点硬编码绑定只读工具白名单（如 `query_service_status`），并在调用总线断言拦截修改类工具，彻底隔绝提示词注入引发越权执行的风险。

### 2. 四态工具执行台账（ToolExecutionLedger）
- 针对外部网络调用超时风险，将工具生命周期细分为 `STARTED`、`SUCCEEDED`、`FAILED`、`UNKNOWN`。
- **调用前严格落盘**：发起真实外部调用前，必须在独立事务中落盘 `STARTED` 状态与全局唯一 `Idempotency-Key`。
- **阻断盲目重试**：遇网络超时或挂死，标记为 `UNKNOWN`（存疑态），坚决拒绝自动重发，阻断高危写操作重复执行。

### 3. CAS 乐观并发与租约抢占（Lease Control）
- 数据模型引入 `version_id_col`，在工单状态跃迁与结果写入时执行 CAS（Compare-And-Swap）乐观锁校验，防止多 Worker 并发争抢导致的脏写。
- 引入 `lease_until` 租约超时机制，支持异常崩溃节点的租约自愈接管，避免分布式死锁。

### 4. Fail-Closed 对账与单事务原子恢复
- 任务执行中断或进入未决状态时，触发 **Fail-Closed** 安全策略，工单自动流转为 `NEEDS_RECONCILIATION`（待对账）熔断状态。
- 由 `ServiceDeskReconciliationService` 在**单数据库事务**内完成人工核验、状态修正、补偿操作与审计流水持久化，杜绝二次状态撕裂。

### 5. Model Context Protocol (MCP) 服务端标准实现
- 基于 HTTP POST JSON-RPC 2.0 规范实现 OpsPilot MCP 服务端，标准化暴露运维诊断与规程检索工具。
- 规范实现四大核心协议方法：`initialize`（能力协商）、`ping`（健康探活）、`tools/list`（Schema 获取）、`tools/call`（受控工具执行）。

### 6. 轻量 SOP 检索与段落级归因（Citation Grounding）
- 设计基于 **Token Overlap** 的 IT 规程检索算法，精准识别错误码、命令参数等硬编码专有实体。
- 引入相关度门限（`min_score=0.15`）阻断弱相关幻觉；强制在输出中注入规程段落锚点，实现可解释事实归因。

---

## 🛠️ 技术栈清单

- **后端运行时**：Python 3.12 · FastAPI · Pydantic v2 · asyncio · Uvicorn
- **Agent 编排**：LangGraph · StateGraph · Multi-Agent 架构 · Tool Calling
- **存储与一致性**：SQLAlchemy 2.0 · PostgreSQL / SQLite · Alembic · CAS 乐观锁 · 租约机制
- **协议与接口**：Model Context Protocol (MCP HTTP JSON-RPC 2.0) · SSE 流式推送 · RESTful API
- **自动化测试**：Pytest (345 项测试覆盖) · 内存确定性测试套件

---

## 🚀 极速本地启动与体验

### 1. 环境准备
项目采用现代 Python 包管理工具 `uv`（也可以使用标准 `venv` + `pip`）：
```bash
# 克隆仓库
git clone https://github.com/VivaLaVidad/OpsPilot.git
cd OpsPilot

# 安装依赖
uv sync
```

### 2. 启动本地交互式控制台
项目内置开箱即用的本地演示环境，自动准备轻量数据库 Schema、演示租户数据与 Web 控制台：
```bash
uv run python scripts/run_local_demo.py
```

终端将打印如下启动信息：
```text
==============================================================================
 OpsPilot - Local Interactive Demo Environment (Milestone 2D.4 Ready)
==============================================================================
 Web Console:   http://127.0.0.1:8000/demo
 Swagger UI:    http://127.0.0.1:8000/docs
 ReDoc UI:      http://127.0.0.1:8000/redoc
 Database:      .../AppData/Local/Temp/opspilot_demo.db
==============================================================================
```

- **交互控制台**：浏览器打开 `http://127.0.0.1:8000/demo`，支持提交运维诊断、模拟外部超时触发 `NEEDS_RECONCILIATION`，并体验 Stripe Workbench 风格的人工对账与恢复。
- **Swagger 文档**：访问 `http://127.0.0.1:8000/docs` 查看完备的 OpenAPI 接口定义。

---

## 🧪 自动化测试验证

本项目遵循严格的防御性测试驱动开发流程，测试套件分为**离线纯内存确定性测试**与**依赖外部中间件的受控跳过测试**：

```bash
# 运行完整测试套件
uv run pytest -v
```

**测试运行产出概览**：
```text
======================= 328 passed, 17 skipped in 18.24s =======================
```
- **328 项通过（Passed）**：涵盖 LangGraph 工作流路由、工具白名单拦截、Token Overlap 规程检索算法、Pydantic Schema 校验、CAS 乐观锁并发冲突模拟与单事务对账逻辑。
- **17 项受控跳过（Skipped）**：
  - **14 项 PostgreSQL 集成测试**：验证真实 PG 引擎的并发写锁与 JSONB 索引（本地免装 Docker 默认跳过，配置 `RUN_POSTGRES_TESTS=1` 时执行）；
  - **3 项在线 LLM Live Smoke 测试**：需配置商用模型 Key（`LIVE_LLM_API_KEY`）执行，避免日常 CI 产生公网 Token 费用与网络闪断风险。

---

## 📁 核心目录结构

```text
OpsPilot/
├── backend/
│   ├── app/
│   │   ├── agent/                 # Agent 核心逻辑、多角色节点与工具注册中心
│   │   ├── api/                   # FastAPI 路由、v1 接口、依赖注入与请求 Schema
│   │   ├── core/                  # 全局配置、异常处理、安全中间件
│   │   ├── db/                    # SQLAlchemy 2 基础模型、Session 机制与 ORM 拦截事件
│   │   │   └── models/            # 工单、工具台账、审计日志等核心数据表模型
│   │   ├── knowledge/             # IT-SOP 知识库存储与 Token Overlap 检索服务
│   │   ├── mcp/                   # MCP (JSON-RPC 2.0) HTTP 服务端协议实现
│   │   ├── repositories/          # 数据仓储层（防并发冲突与封装查询）
│   │   ├── services/              # 业务服务层（对账服务、租约自愈、工作流执行引擎）
│   │   ├── static/                # 本地演示控制台前端静态资源
│   │   └── main.py                # FastAPI 应用入口
│   ├── migrations/                # Alembic 数据库迁移版本脚本
│   └── tests/                     # 345 项单元与集成测试用例集
├── docs/                          # 系统设计架构、PRD、安全治理与各里程碑交付文档
├── scripts/                       # 本地演示与环境初始化脚本
├── pyproject.toml                 # 现代化 Python 依赖与工程配置
└── README.md                      # 项目说明文档
```

---

## 📄 开源许可证

本项目采用 [MIT 许可证](LICENSE)。
