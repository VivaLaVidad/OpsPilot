# Milestone 2D.1.3 面试问答与代码证据

以下回答只描述当前仓库已实现内容。LangGraph 图使用本地 Mock 工具和 Fake LLM 测试；没有真实模型、PostgreSQL 或企业 IT 系统验收。

## 1. 为什么使用 LangGraph，而不是简单函数链？

当前流程有明确分支：理解失败、需要澄清、权限人工处理、软件不在白名单、允许查询、工具失败和工作流终结。StateGraph 把节点输入输出及条件路由显式化，状态由 TypedDict 管理，测试可以验证实际分支和副作用边界。对于未来单一路径且无分支的场景，简单函数链也足够；引入 LangGraph 是为了让当前有状态、多分支流程可读、可测试，不是因为它能自动保证可靠恢复。

代码：`backend/app/agent/workflow.py` 的 `AgentState`、`_build_graph()`、`_after_*()`。测试：`test_deterministic_non_tool_routes_do_not_call_tool`、`test_invalid_llm_output_fails_workflow_without_tool_execution`。

## 2. StateGraph 的 State、Node、Edge 各做什么？

State 持有本次执行需要的数据；Node 对 state 做一个边界清楚的步骤并返回增量；Edge 决定下一步。OpsPilot 图有 `load_request`、`understand`、`route`、`query_service_status`、`compose_result`、`finalize_workflow`。条件边只依据状态中的后端路由结果选择工具或安全出口。

代码：`workflow.py` 的 `AgentState` 和 `_build_graph()`。可检查真实 Mermaid 图：`build_service_desk_agent(...).graph().get_graph().draw_mermaid()`。测试：`test_factory_builds_fake_agent_without_credentials`。

## 3. 为什么 LLM 不应直接决定权限和工具？

模型输出是不可信文本；格式正确也不代表授权。当前 Pydantic 模型不含 tenant/requester/tool/授权范围字段；路由代码只接受 CRM、BUILD_CONSOLE 两个后端白名单标识；权限变更线索只进入 `MANUAL_SUPPORT_REQUIRED`，不触发写操作。

代码：`schemas.py` 的 `AccessIssueUnderstanding`、`tools/service_status.py` 的 `SoftwareId` 和 `canonical_software_id()`、`workflow.py` 的 `_route()`。测试：非法额外字段、伪造身份/工具字段和 Prompt Injection 用例。

## 4. Tool Calling 与后端工具授权有什么区别？

模型提出“需要什么能力”只是意图，不等于系统授予能力。本阶段没有让模型发任意 tool call；后端判断满足固定规则后构造 `ServiceStatusQuery` 并调用固定 `query_service_status`。没有动态 import、任意 URL、Shell 或 SQL。

代码：`workflow.py` 的 `_route()` 与 `_query_service_status()`；`tools/execution.py` 固定 `TOOL_NAME`。测试：不支持软件、权限变更和注入输入均断言 `call_count == 0`。

## 5. 如何实现幂等和安全重放？

本阶段以 WorkflowExecution ID、固定工具名和 operation version 构造工具 key；参数 hash 由现有 `canonical_request_hash()` 覆盖 workflow id、工具名、参数及版本。首次执行先登记 STARTED，成功后保存经过 Schema 验证的结果。相同请求且账本 SUCCEEDED 时重用结果；同 key 参数不同报冲突；STARTED/FAILED/UNKNOWN 不自动再次调用。

代码：`tools/execution.py`、`services/tool_execution.py`。测试：`test_tool_executor_replays_terminal_result_without_reinvoking_tool`、`test_tool_executor_rejects_same_key_with_different_parameters`、`test_started_ledger_row_is_not_reexecuted_automatically`。

## 6. 为什么不能声称 exactly-once？

账本事务与工具调用是不同事务。即使这是本地 Mock，未来外部系统可能已完成请求但响应/结果写库失败；数据库无法单方面知道外部副作用是否完成。本实现选择保留 STARTED 并拒绝盲目重跑，但生产恢复需要租约、接收端幂等或状态对账。

证据：`ServiceStatusToolExecutor.execute()` 先 `register_or_get()`，再调工具，最后 `record_outcome()`；没有共同的分布式事务。

## 7. 如何处理工具执行失败？

工具异常或结果 Schema/软件标识不一致时，账本保存 `FAILED` 和固定错误码，不保存原始异常；图把 WorkflowExecution 转到 FAILED，答复不声称服务正常。持久化结果失败时图也不会报告工具成功。

代码：`tools/execution.py`、`workflow.py` 的 `_query_service_status()` 与 `_finalize_workflow()`。测试：`test_tool_failure_is_recorded_and_never_claimed_as_success`、`test_tool_result_for_wrong_software_is_recorded_as_failure`。

## 8. 为什么不能在模型调用期间持有数据库事务？

模型调用有外部延迟且可能超时；持有事务会延长锁和连接占用。当前 `load_request` 使用短 Session 读取并提交/关闭后，异步 `understand` 才调用 Adapter；工具账本登记、工具执行和结果写入也是分段处理。

代码证据：`workflow.py` `_load_request()`、`_understand()`，`tools/execution.py` 的独立 Session scope。该事务间隔设计有代码证据；SQLite 不证明 PostgreSQL 锁时长或并发行为。

## 9. WorkflowExecution 与 Graph State 为什么分离？

WorkflowExecution 是数据库中的业务状态和版本事实源，用现有 CAS Service 做 QUEUED→RUNNING→终态迁移。Graph State 是一次图调用的数据流，包含本次路由与结果。将 ORM Session 或完整 ORM 对象塞入 State 会混淆事务、序列化和生命周期。

代码：`workflow.py` 的 `AgentState`、`_transition()`、`_finalize_workflow()`；`services/workflow_execution.py` 的 `transition()`。

## 10. 为什么内存 State 不等于持久化恢复？

当前没有 checkpointer。进程结束后内存 State 消失；WorkflowExecution 和 ToolExecution 仍保留业务状态/工具结果，但本图没有从中间节点 resume 的能力。`graph_thread_id` 只是已有业务关联字段，不等于保存 LangGraph checkpoint。

证据：`workflow.py` 使用 `builder.compile()`，没有配置 checkpointer；`AgentState` 只在 `ainvoke()` 的单次调用中创建。

## Milestone 2D.1.4：HTTP、Ticket fallback 与业务结果

### 11. ServiceDeskRequest、WorkflowExecution、ToolExecution、Ticket 各自是什么事实？

ServiceDeskRequest 保存员工原始输入、当前业务 outcome 和面向用户的安全答复；WorkflowExecution 保存执行生命周期/CAS 版本及可选 Ticket 关联；ToolExecution 是单个工具尝试的幂等账本；Ticket 是需要 IT 人工处理的业务工单。LangGraph State 只承载一次图调用，不作为事实源。

代码：`backend/app/db/models/service_desk.py`、`workflow.py`、`tickets.py`；测试：`test_service_desk_api.py`、`test_service_desk_result.py`。

### 12. 为什么要单独持久化业务答复？

LangGraph State 当前没有 checkpoint；进程退出后不能靠内存拿到最终答复。将 outcome/安全 response 存入 ServiceDeskRequest 后，重复 POST 与 GET 可以读回同一业务结果，不必再调用模型或工具。

代码：`services/service_desk_result.py` 的 `ServiceDeskCompletionService` / `ServiceDeskQueryService`；测试：`test_crm_post_persists_answer_and_get_returns_same_result`、`test_duplicate_post_replays_without_second_graph_ticket_or_tool_call`。

### 13. 如何保证 Ticket 创建幂等？

幂等键由服务端基于 ServiceDeskRequest UUID 构造；request_hash 覆盖请求、workflow、tenant 配置的部门、分类和标题。数据库唯一约束 `(tenant_id,idempotency_key)` 处理并发竞争；只识别该约束冲突并读取同租户 winner，hash 不同则冲突。Ticket、Workflow link/state 与结果在同一短事务中提交。

代码：`repositories/ticket.py`、`services/ticket_fallback.py`、`services/service_desk_result.py`、迁移 `0004_service_desk_outcomes_and_ticket_scope.py`；测试：`test_ticket_fallback.py`、`test_ticket_and_result_roll_back_when_workflow_cas_fails`。SQLite 测试不证明 PostgreSQL 的竞争等待/隔离行为。

### 14. 为什么 Completion Service 使用短事务？

Intake transaction 只保存请求和 PROCESSING 状态；LLM、图和本地工具执行期间没有业务事务。完成后短事务执行 Ticket 幂等写入、Workflow expected-version/state CAS、ticket link 和业务结果更新；任一失败回滚所有数据库写入。

证据：`services/service_desk_intake.py`、`api/v1/service_desk.py`、`services/service_desk_result.py`；测试：`test_ticket_and_result_roll_back_when_workflow_cas_fails`。

### 15. 如何避免并发/重复 POST 再次执行图？

Intake 使用已有 WorkflowExecution 租户范围唯一幂等键；只有成功创建的新 ServiceDeskRequest 才进入图。重放读结果或 Processing 状态。图自身再以 QUEUED→RUNNING CAS 声明执行权；版本不匹配不会覆盖其他执行者。SQLite 未验证 PostgreSQL 并发行为。

代码：`api/v1/service_desk.py`、`services/service_desk_intake.py`、`agent/workflow.py::_load_request`；测试：`test_duplicate_post_replays_without_second_graph_ticket_or_tool_call`、`test_duplicate_queued_post_returns_processing_without_running_graph`。

### 16. STARTED 工具账本为什么进入 NEEDS_RECONCILIATION？

STARTED 既可能是仍在执行，也可能是进程在结果写回前中断；没有证据证明工具未产生效果。API 只返回 HTTP 202 与安全对账说明，不标成功/失败，不自动重跑。没有后台恢复或人工操作 UI。

代码：`services/service_desk_result.py::ServiceDeskQueryService.get`、`agent/tools/execution.py::_replay`；测试：`test_started_tool_ledger_returns_reconciliation_without_reexecution`。

### 17. 客户端为什么不能提交部门或租户 ID？

请求模型 `extra="forbid"` 只接受 message；tenant/actor 来自当前 development/test server resolver，部门来自服务端 Settings 并在创建时验证同租户。生产 JWT/RBAC 尚未实现，不能描述为正式认证或生产级多租户。

代码：`api/schemas/service_desk.py`、`api/dependencies/tenant.py`、`services/ticket_fallback.py`；测试：`test_cross_tenant_get_is_not_found_and_untrusted_ids_are_forbidden`、`test_ticket_fallback_fails_closed_without_or_with_foreign_department`。

### 18. 本阶段能证明什么，不能证明什么？

可以证明本地 SQLite/Fake 下的 HTTP、业务持久化、Ticket fallback、租户范围查询、幂等重放、CAS 回滚和迁移 schema regression。不能证明真实 PostgreSQL migration、行锁/并发冲突、真实模型供应商、真实 ITSM、生产认证、Exactly-once 或进程恢复。

## 可诚实写入简历的表达

> 实现 LangGraph 单 Agent 服务台诊断图，按确定性后端规则调用白名单本地只读 Mock 工具；复用 SQLAlchemy ToolExecution 执行账本实现成功结果重放、参数冲突保护及 WorkflowExecution CAS 状态迁移，并以 SQLite/Fake 测试覆盖失败分支和租户隔离。

不能声称真实企业服务接入、真实模型成功、PostgreSQL 并发验证、生产级多租户、持久恢复、完整审批或 exactly-once。
