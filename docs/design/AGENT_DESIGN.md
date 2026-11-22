# Agent 工作流设计

## 当前实现状态（Milestone 2D.1.4）
当前代码实现了最小 LangGraph 单 Agent 服务台诊断图和 HTTP POST/GET：加载租户范围 ServiceDeskRequest、通过 `AccessIssueUnderstandingService` 做结构化理解、按后端规则路由、对固定软件白名单调用本地只读模拟状态目录、写 ToolExecution 执行账本。HTTP 模式使用 deferred finalization，由 Completion Service 在短事务内完成 Ticket fallback（如需）、Workflow CAS/link 和 ServiceDeskRequest 结果保存。没有 RAG、MCP、正式 JWT/RBAC、真实 ITSM/企业工具或已验证的真实模型调用。

Graph State 是单次执行的数据流，不包含 Session、Engine 或密钥。ServiceDeskRequest 保存原始请求事实，WorkflowExecution 保存业务执行状态，ToolExecution 保存工具调用状态/结果。当前未配置 LangGraph checkpointer；`graph_thread_id` 只作为已有工作流关联标识，不能提供进程重启后的状态恢复。

OpenAI-compatible Adapter 使用 Chat Completions JSON mode（可配置为只依赖提示词），但 JSON mode 不等同于供应商保证的 JSON Schema constrained output。供应商返回仍是不可信内容，必须本地校验。Fake 模式不访问网络；真实 API 调用尚未执行。当前固定本地目录仅模拟 CRM 与 BUILD_CONSOLE 状态，不连接企业服务。

## 责任边界
采用单主Agent工作流，不引入多Agent。主流程负责状态编排；LLM仅做意图/字段候选、受证据约束的自然语言生成和可选分类建议。确定性代码负责认证、ACL、优先级/SLA规则、状态迁移、工具白名单、审批门禁、幂等、数据库写入和结果验证。模型输出经Pydantic schema校验，失败可一次修复/重试，之后澄清或转人工。

## 当前 2D.1.4 实际调用图
```mermaid
flowchart LR
  HTTP[POST + Idempotency-Key] --> I[Intake: request + PROCESSING transaction]
  I -->|new request only| L[load_request: tenant scoped load + QUEUED to RUNNING CAS]
  I -->|replay| Q[tenant-scoped persisted result/status]
  L -->|valid and started| U[understand: shared Pydantic-validated LLM service]
  L -->|not found or conflict| C[compose_result]
  U -->|validated| R[route: deterministic backend rules]
  U -->|LLM or schema failure| C
  R -->|allowlisted read only query| T[query_service_status: ToolExecution ledger + local Mock catalog]
  R -->|clarify, unsupported, permission request, failure| C
  T --> C
  C --> F[deferred finalize for HTTP]
  F --> T{fallback required?}
  T -->|yes| K[short transaction: idempotent Ticket + workflow link + result]
  T -->|no| S[short transaction: workflow CAS + result]
  K --> END[HTTP response / GET persisted outcome]
  S --> END
  Q --> END
```

业务规则：诊断可用状态为 `ANSWERED/SUCCEEDED`；澄清为 `NEEDS_CLARIFICATION/WAITING_USER`；权限变更、未知软件、服务状态降级/故障/未知则创建普通 OPEN Ticket 并使 Workflow 进入 `WAITING_USER`。LLM、工具或持久化错误不自动创建 Ticket，失败结果安全持久化为 `FAILED`。Ticket 仅由已验证的服务端 IT Support department UUID 路由。权限请求不会执行权限修改或真实审批。

相同 Idempotency-Key 请求重放时读取持久化结果，不再启动图。已排队或执行中的请求不启动第二个图；存在 `STARTED` 工具账本时 API 返回 `NEEDS_RECONCILIATION`，不会再次调用工具。该机制不是后台任务恢复，进程中断后的 RUNNING 状态仍需人工核查。

当前没有配置 checkpointer。WorkflowExecution 的 `graph_thread_id` 保留为持久业务关联字段并在 State 中承载；LangGraph State 仅用于本次调用，不提供进程重启恢复。

## 后续目标架构（尚未实现部分）
```mermaid
flowchart LR
 V[输入校验]-->I[意图/实体提取]
 I-->R[权限过滤检索]
 R-->Q[证据充分性规则]
 Q--不足-->C[澄清/转人工]
 Q--充足-->P[规划与业务规则]
 P-->G{动作风险}
 G--只读-->T[受控工具调用]
 G--高风险-->A[持久化审批中断]
 A-->|批准后恢复|T
 A-->|拒绝/超时|F[安全结束/升级]
 T-->X[结果验证与工单事务]
 X-->O[引用回答/审计/Trace]
```

## 工具契约
| 工具 | 输入/输出 | 权限 | 超时/重试 | 幂等与错误 |
|---|---|---|---|---|
| search_knowledge | query, filters → chunks+引用 | 后端按主体算ACL | 5s；只读可有限重试 | 无副作用；AUTH/INDEX/TIMEOUT |
| get_ticket | ticket_id → ticket | owner/队列策略 | 3s；2次退避 | 只读；NOT_FOUND/FORBIDDEN |
| create_ticket | typed ticket fields → ticket id | 用户可创建；字段由规则校验 | 5s；不盲重放 | 必须Idempotency-Key；CONFLICT/VALIDATION |
| update_ticket | id, version, transition → ticket | assigned agent/管理员 | 5s；乐观锁冲突不重试 | transition+version；INVALID_STATE/CONFLICT |
| get_approval / submit_approval | approval id, decision, comment → status | 指定审批人 | 3s；冲突后读状态 | approval一次决策；EXPIRED/ALREADY_DECIDED |
| get_task_status | run_id → state | run参与者/管理员 | 3s；安全重试 | 只读；NOT_FOUND |

所有工具使用JSON Schema、服务端身份上下文、RBAC与资源级授权；模型不能传入主体身份或任意SQL/URL。不可重试业务拒绝；网络结果不明时先按幂等键查询。

## 可靠策略
最大节点步数固定（建议12，架构配置）；不允许模型循环选工具。单次模型失败降级为澄清/人工。外部工具超时进入UNKNOWN并查幂等记录，避免盲目重复。Prompt injection只作为被引用的不可信内容，工具权限由代码决定。审批期间保存run_id、checkpoint、待执行命令摘要、策略版本；批准后重新校验授权、资源版本和风险策略再执行。
