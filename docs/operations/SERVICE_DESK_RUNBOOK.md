# OpsPilot Service Desk FDE Troubleshooting Runbook

> 面向一线技术支持、FDE（Forward Deployed Engineer）与运维值班人员的实用排障手册。聚焦真实故障诊断、卡死恢复、受控对账与执行轨迹回放。

---

## 1. 核心运维原则与安全红线

1. **绝对禁止盲目自动重跑 `STARTED` 状态工具**：
   - 工具执行账本记录为 `STARTED` 表示调用已经发出，但尚未收到或持久化确认结果。外部系统可能已经执行了变更（或产生了不可逆副作用）。
   - 自动重试可能引发重复计费、重复建单、状态撕裂甚至数据覆盖；必须经由人工/外部核实后，通过受控对账（Reconciliation）安全收口。
2. **CAS 乐观锁防并发覆盖**：
   - 任何人工干预或滞留恢复均基于 `WorkflowExecution.version` 与现有状态进行 CAS 更新。若并发请求已先一步完成，对账操作将安全抛出冲突（`409 Conflict`）或幂等返回既有收据，绝不破坏一致性。
3. **租户严格隔离**：
   - 所有排障 API（`GET /trace`、`POST /reconcile`）均由服务端可信提取 `TenantContext`，跨租户查询或对账统一返回 HTTP 404，不泄露任何外部数据。
4. **日志与轨迹严格脱敏**：
   - 绝不打印员工提交的敏感长篇原文或 Prompt，绝不记录任何 API Key，HTTP 状态码仅透传整型 `http_status`。
5. **HTTP 连接池治理与抖动防护**：
   - 生产环境中 LLM 适配器底层 HTTP 客户端挂载于 FastAPI `lifespan` 应用级单例生命周期，严禁在请求级依赖内频繁创建与关闭连接池（规避 Pool Churn）。

---

## 2. 环境变量与运行配置检查清单

| 配置项 | 默认/要求 | 生产/联调要求 | 常见异常表现 |
|---|---|---|---|
| `OPSPILOT_APP_ENV` | `development` / `test` | `production`（严禁开发 resolver） | 非法环境请求返回 HTTP 503 `TENANT_CONTEXT_UNAVAILABLE` |
| `OPSPILOT_DEVELOPMENT_TENANT_ID` | UUID | 仅在 dev/test 允许 | 缺失导致无法解析默认租户 |
| `OPSPILOT_DEVELOPMENT_ACTOR_ID` | UUID | 仅在 dev/test 允许 | 缺失导致请求归属校验失败 |
| `OPSPILOT_IT_SUPPORT_DEPARTMENT_ID` | UUID | 必须指向有效活跃的 IT 部门 | 缺失或无效导致工单回退建单返回 `TICKET_ROUTING_UNAVAILABLE` |
| `OPSPILOT_LLM_PROVIDER` | `fake` / `openai_compatible` | 生产对接实际百炼/DashScope/OpenAI | 未配置引发模型初始化失败 |
| `OPSPILOT_LLM_API_KEY` | `sk-...` | 严禁明文提交 Git，生产走密钥注入 | 上游 401 Unauthorized / 无权调用 |
| `OPSPILOT_LLM_BASE_URL` | URL | 供应商兼容端点（如百炼兼容端点） | DNS 超时或 Connection Refused |
| `OPSPILOT_LLM_MODEL` | 字符串 | 目标模型名称（如 `qwen3.7-plus`） | 上游 404 Invalid Model |
| `OPSPILOT_LLM_RESPONSE_MODE` | `json_object` | 默认标准 JSON Object 模式 | 产生非法非结构化输出 |
| `OPSPILOT_LLM_TIMEOUT_SECONDS` | `15.0` | 结合网络延迟调整（推荐 15-30s） | 超时触发 `UNDERSTANDING_TIMEOUT` |

---

## 3. 常见错误码与故障排查表

| 错误特征 / 错误码 | 触发链路 | 根本原因 | 标准处理动作 |
|---|---|---|---|
| **`UNDERSTANDING_TIMEOUT`** | Agent 理解节点 | 上游模型供应商响应超过设定的 `timeout_seconds` | 检查供应商端点网络；若为大模型长思考耗时，适当调大 `OPSPILOT_LLM_TIMEOUT_SECONDS`；服务会自动 fail-closed 转工单。 |
| **`http_status=402`** | LLM Adapter 调用 | 供应商账号余额耗尽 / 欠费停机 | 充值模型供应商账号；严禁伪造调用；系统已按设计 fail-closed 阻止故障扩散。 |
| **`http_status=429`** | LLM Adapter 调用 | 供应商接口触发并发限流（Rate Limit） | 调整客户端限流策略或向供应商申请更高 TPM/RPM 配额。 |
| **`TOOL_EXECUTION_IN_PROGRESS`** | 工具执行调度 | 上一次执行登记为 `STARTED`，本次重试发现未完成状态 | 该工具正在执行或已卡死；**绝不自动重试**；等待执行超时后由 Recovery 升级或由 FDE 进行受控对账。 |
| **`EXECUTION_STALE_NEEDS_RECONCILIATION`** | 卡死扫描服务 | 工作流超过阈值未完成或租约过期，已被标记安全停车 | 请求进入 `NEEDS_RECONCILIATION`；通过 `GET /trace` 审查滞留原因，执行对账 SOP。 |
| **`NEEDS_RECONCILIATION` (HTTP 202)** | 服务台查询 / 回放 | 工具执行中断、网络掉线或已由恢复服务标记 | 执行 `GET /trace` 查看挂起状态；执行人工对账 SOP。 |
| **`IDEMPOTENCY_CONFLICT` (HTTP 409)** | Intake / 工具调度 | 相同 `Idempotency-Key` 携带了不同的请求内容 | 确认客户端重试是否篡改了请求体；若为不同业务请求，必须更换新的唯一 `Idempotency-Key`。 |
| **`RECONCILIATION_CONFLICT` (HTTP 409)** | 对账接口 | 请求已到达终态，且当前决议与既有结果冲突 | 确认工单或诊断是否已被其他运维人员处理；相同决议幂等返回，冲突决议安全拒绝。 |

---

## 4. 全链路执行轨迹排障流程（`GET /trace`）

当收到用户求助或报警发现某请求处于 `NEEDS_RECONCILIATION` 或异常终态时，首要动作为提取全链路 Trace。

### 调用示例
```http
GET /api/v1/service-desk/requests/00000000-0000-0000-0000-000000000001/trace HTTP/1.1
Host: 127.0.0.1:8000
X-Request-ID: op-diag-trace-001
```

> **注意**：`X-Request-ID` 支持客户端传入，需满足 `^[A-Za-z0-9_.-]{1,64}$`。超长或含非法字符时服务端将自动生成合法的 UUID4 并回写响应头。

### Trace 结构与检查项
1. **`request`**：
   - 检查 `outcome`（是否为 `NEEDS_RECONCILIATION`、`PROCESSING`、`FAILED`、`ANSWERED`）。
   - 检查 `submitted_text_preview` 确认员工描述（安全截断防泄密）。
2. **`workflow`**：
   - 检查 `state`（是否停留在 `RUNNING`）、`version`（CAS 版本号）、`error_code`。
3. **`tool_executions`**：
   - 检查账本记录列表中是否存在 `status == "STARTED"` 的工具记录；
   - 查看 `tool_name` 与 `idempotency_key`，定位停滞在哪个外部系统。
4. **`ticket`**：
   - 若系统已降级创建人工工单，查看工单 ID 与状态；若无工单且工具未决，准备受控对账。
5. **`audit_logs`**：
   - 检查该请求经历的历史审计动作（如 `workflow.stale_escalated`、`reconcile`）。

---

## 5. 受控对账标准操作程序（SOP）

当确认请求处于 `NEEDS_RECONCILIATION` 时，运维人员通过核实外部系统实际情况，选择以下两种决议之一进行收口：

### 决议分支一：确认工具成功（`CONFIRM_TOOL_SUCCEEDED`）
**适用场景**：运维人员手动登录或通过只读后台确认目标服务（如 CRM、BUILD_CONSOLE）确实正常或确实存在故障，并提供经过结构化验证的 `tool_result`。

```http
POST /api/v1/service-desk/requests/{request_id}/reconcile HTTP/1.1
Host: 127.0.0.1:8000
Content-Type: application/json
X-Request-ID: op-recon-001

{
  "resolution": "CONFIRM_TOOL_SUCCEEDED",
  "tool_result": {
    "software_identifier": "CRM",
    "service_status": "OPERATIONAL",
    "availability": "AVAILABLE",
    "incident_summary": null,
    "checked_at": "2026-11-21T10:00:00Z"
  },
  "comment": "FDE 外部核实 CRM 状态正常"
}
```
**系统行为**：
- `ToolExecution` 由 `STARTED` 更新为 `SUCCEEDED`，写入确认的结果与完成时间；
- 若 `availability == AVAILABLE`：请求结果转为 `ANSWERED`，Workflow 转为 `SUCCEEDED`，不建孤儿工单；
- 若 `availability != AVAILABLE`：请求结果转为 `TICKET_CREATED`，原子创建 IT 支持工单，Workflow 转为 `WAITING_USER`；
- 追加一条脱敏的 `AuditLog`。

---

### 决议分支二：确认工具失败并转人工升级（`CONFIRM_TOOL_FAILED_AND_ESCALATE`）
**适用场景**：外部服务完全失联、调用超时、或副作用无法判定，交由人工 IT 支持跟进（或直接中止）。

#### 方式 A：默认转人工工单（`create_ticket: true`，默认值）
```http
POST /api/v1/service-desk/requests/{request_id}/reconcile HTTP/1.1
Host: 127.0.0.1:8000
Content-Type: application/json
X-Request-ID: op-recon-002

{
  "resolution": "CONFIRM_TOOL_FAILED_AND_ESCALATE",
  "error_code": "EXTERNAL_SERVICE_UNREACHABLE",
  "comment": "CRM 监控网关无响应，已建工单流转现场支持",
  "create_ticket": true
}
```
**系统行为**：
- `ToolExecution` 由 `STARTED` 更新为 `FAILED`，记录错误码；
- 原子创建 IT 支持工单（防重复），请求结果更新为 `TICKET_CREATED`，Workflow 转为 `WAITING_USER`；
- 追加一条脱敏的 `AuditLog`。

#### 方式 B：直接终止无须工单（`create_ticket: false`）
```http
POST /api/v1/service-desk/requests/{request_id}/reconcile HTTP/1.1
Host: 127.0.0.1:8000
Content-Type: application/json
X-Request-ID: op-recon-003

{
  "resolution": "CONFIRM_TOOL_FAILED_AND_ESCALATE",
  "error_code": "EXTERNAL_FATAL_ERROR",
  "comment": "外部环境已废弃，直接收口",
  "create_ticket": false
}
```
**系统行为**：
- `ToolExecution` 由 `STARTED` 更新为 `FAILED`；
- 不创建工单，请求结果更新为 `FAILED`，Workflow 转为 `FAILED`；
- 追加一条脱敏的 `AuditLog`。

---

## 6. 一分钟本地快速体验（Demo Script 指引）

本地开发者、评测人或面试官可在 1 分钟内通过 SQLite 临时数据拉起最小可运行环境并体验对账与 Trace 回放：

```bash
# 1. 运行本地轻量演示初始化脚本（启动内嵌 Uvicorn 服务）
uv run python scripts/run_local_demo.py

# 或仅完成 SQLite 表结构与幂等种子写入（不启动服务）：
uv run python scripts/run_local_demo.py --no-serve
```

在另一终端中即可按控制台 Banner 打印的 cURL 指令完整体验：
1. `POST /api/v1/service-desk/requests`（提交服务台问题）
2. `GET /api/v1/service-desk/requests/{id}/trace`（全链路轨迹溯源）
3. `POST /api/v1/service-desk/requests/{id}/reconcile`（受控人工干预与对账）

---

## 7. 零构建依赖「Agent 诊断与运维轨迹演示台」（`/demo`）

为了满足技术面试投屏、架构答辩或现场录屏演示的高效展示需求，OpsPilot 交付了零前端构建依赖（纯原生 HTML5/CSS3/Vanilla JS）的企业暗色风格演示控制台，随后端 Uvicorn 自动挂载：

- **访问地址**：`http://127.0.0.1:8000/demo`
- **四大核心功能区域**：
  1. **顶部状态条（Runtime Info Bar）**：
     - 调用 `GET /api/v1/service-desk/runtime-info` 实时展示环境（`app_env`）、模型供应商、模型标识、输出模式（`json_object`）、数据库方言与允许工具列表。严格脱敏，不泄露任何 API Key 或敏感连接串。
  2. **左侧工单提交与场景一键触发区（Intake & Scenarios Panel）**：
     - 支持直接输入文本提交，或一键点击 5 种典型 Agent 生产场景：
       - `场景 A：CRM 正常诊断（工具查询 + 成功答复）`
       - `场景 B：Figma 权限不足（直接转交人工工单）`
       - `场景 C：模糊描述（触发澄清分支）`
       - `场景 D：大模型 402/超时异常（Fail-Closed 安全降级）`
       - `场景 E：卡死注入与受控对账（模拟 STARTED 挂起并触发人工对账）`
  3. **中部请求列表区（Recent Requests List）**：
     - 调用 `GET /api/v1/service-desk/requests?limit=20` 展示当前租户最近请求；
     - 包含状态彩标（`ANSWERED` 绿、`TICKET_CREATED` 蓝、`NEEDS_RECONCILIATION` 橙、`PROCESSING` 黄、`FAILED` 红）；
     - 支持自动 5 秒轮询刷新或手动一键刷新。
  4. **右侧执行轨迹与受控对账干预区（Execution Trace & Reconciliation Panel）**：
     - 点击列表任一请求即刻调用 `GET /trace` 渲染全链路流水线（Workflow 状态、耗时、重试、错误码、Tool Execution 账本明细、关联 Ticket 与 Append-Only 审计日志）；
     - 若请求处于 `NEEDS_RECONCILIATION`，自动展开人工受控对账表单，支持在线选择 `CONFIRM_TOOL_SUCCEEDED`（带结构化可用性结果）或 `CONFIRM_TOOL_FAILED_AND_ESCALATE`（可勾选是否补建工单），完成现场对账与实时状态刷新。
- **环境隔离保护**：
  - 辅助模拟卡死接口 `POST /api/v1/service-desk/demo/simulate-stalled` 在 `app_env="production"` 下严格返回 `403 Forbidden`，严禁在生产环境模拟注入。
