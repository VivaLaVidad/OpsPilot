# Milestone 2D.1.3 实施与验收报告

## 1. 最终结论

**`PASS_WITH_LIMITATIONS`**

已实现并在本地 SQLite/Fake 环境验证一个 LangGraph 单 Agent 服务台诊断流程，包含租户范围请求加载、严格结构化理解、确定性路由、本地白名单只读工具、ToolExecution 账本、WorkflowExecution 状态迁移及安全错误出口。未发现 P0/P1 问题。

限制均为明确的阶段边界：PostgreSQL/迁移/并发未验证；没有持久 checkpoint、HTTP 业务 API、Ticket fallback、真实 LLM 或真实企业服务集成。不得据此宣称生产恢复能力或外部服务接入。

## 2. Git 与环境基线

开始与结束均为：

- Branch：`feature/stage-3b-infrastructure`
- HEAD：`a724040c7623e35dfaf8e0276a29fd55f929c2f5`
- 工作区开始前已有大量 2C、2D.1.1、2D.1.2 未提交修改和未跟踪文件；本轮保留这些内容。
- 本轮没有 add、commit、push、reset、clean、stash 或切换分支。
- 未启动 Docker、WSL、PostgreSQL；未连接数据库；未执行 Alembic migration。
- 未发送真实模型请求或连接企业 IT 系统。

## 3. 依赖与兼容性

- `pyproject.toml`：新增 `langgraph>=1.2.24,<1.3.0`。
- `uv.lock`：锁定 `langgraph==1.2.24`；项目虚拟环境 Python 3.12.7、Pydantic 2.14.3。
- LangGraph 1.2.24 的 PyPI 元数据声明 Python `>=3.10`，与本项目 Python 3.12 兼容；当前代码使用 `StateGraph`、`START`/`END`、条件边及异步 `ainvoke`。[LangGraph 1.2.24](https://pypi.org/project/langgraph/1.2.24/) · [StateGraph 条件边参考](https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/langgraph/graph/state.py) · [ainvoke 参考](https://reference.langchain.com/python/langgraph/pregel/main/Pregel/ainvoke)
- 没有添加 `langchain` umbrella package 或供应商集成包；`langchain-core` 等为 LangGraph 的传递依赖。
- `uv lock --check` 已通过。此次没有运行真实模型 API。

## 4. 架构与真实调用流程

```mermaid
flowchart LR
  START --> load_request
  load_request -->|租户/请求人/状态有效| understand
  load_request -->|不存在或状态冲突| compose_result
  understand -->|Pydantic 验证成功| route
  understand -->|超时/异常/非法 JSON| compose_result
  route -->|后端白名单允许| query_service_status
  route -->|澄清/权限人工处理/不支持| compose_result
  query_service_status --> compose_result
  compose_result --> finalize_workflow
  finalize_workflow --> END
```

最大图步数通过 `recursion_limit=10` 限定。图无回环；节点不会让 LLM 动态挑选函数、生成 URL 或 SQL。

`AgentState` 传递：ServiceDeskRequest、tenant、requester、WorkflowExecution 标识/版本/状态、请求正文、经验证理解、确定性路由、工具结果/账本 ID、安全错误码和最终答复。Session、Engine、连接串、API Key 不进入 State。原始员工文本只在本次内存执行中作为模型输入；代码不记录该正文，且没有 checkpointer。

数据职责：`ServiceDeskRequest` 是员工输入事实源；`WorkflowExecution` 保存业务状态和 CAS 版本；`ToolExecution` 保存工具参数指纹、状态、结果或安全错误；LangGraph State 只是单次调用的数据流。已有 `graph_thread_id` 随 WorkflowExecution 载入 State，但没有配置 checkpoint，因此它不是进程重启恢复机制。

## 5. 节点与路由

1. `load_request` 使用 `ServiceDeskRequestRepository(session, tenant_id)` 按租户读取，并核对 requester 与可信 `TenantContext.actor_id` 一致；再读取 workflow，只有 QUEUED 可按既有 CAS 迁移到 RUNNING。不存在和跨租户访问都返回安全的 `REQUEST_NOT_FOUND`。
2. `understand` 只调用 Milestone 2D.1.2 的 `AccessIssueUnderstandingService`。LLM/Schema 失败均写安全错误码，不进入工具节点。
3. `route` 是纯后端规则：权限变更线索转人工支持出口；需要澄清、软件缺失、置信度低于 0.65 时请求澄清；只允许 CRM 和 BUILD_CONSOLE；其余软件拒绝查询。
4. `query_service_status` 在调用前再次读取 WorkflowExecution，检查仍为 RUNNING 且 version 与图状态一致；输入由后端构造为 `ServiceStatusQuery`。状态目录是进程内 Mock catalog，不发网络请求。
5. `compose_result` 校验工具结果 Schema，并区分可用、降级/故障、未知、澄清、人工支持和失败。结果文案明确说明本地 Mock；不把“服务可用”说成“账号权限正常”。
6. `finalize_workflow` 只经 `WorkflowExecutionService.transition()` 和现有状态规则更新：诊断完成→SUCCEEDED，澄清/人工支持/不支持→WAITING_USER，理解/工具失败→FAILED。并发冲突时不会覆盖其他状态，也不会报告本次成功。

权限需求映射到 WAITING_USER，是为了遵循当前领域允许的迁移；本阶段没有 ApprovalRequest 流程，也没有实际人工审批或授权变更。

## 6. 只读工具与执行账本

- `ServiceStatusQuery`、`ServiceStatusResult` 均使用严格 Pydantic Schema；状态与 availability 必须一致，额外字段禁止。
- 固定工具名 `query_service_status`，只允许后端白名单 CRM / BUILD_CONSOLE。没有任意 URL、Shell、SQL、文件系统或外部网络执行能力。
- `ServiceStatusToolExecutor` 复用现有 `ToolExecutionService`。幂等键为 `<workflow_execution_id>:service-status:v1`；已有 `canonical_request_hash()` 还覆盖 workflow id、工具名、规范化参数及 operation version。
- 首次调用先提交 STARTED 登记，再调用本地只读工具，再独立事务写 SUCCEEDED/FAILED 结果。不存在跨 LLM 或工具调用的长数据库事务。
- 相同键、参数相同且已有 SUCCEEDED 结果时从 ToolExecution 读取并重放，调用计数不增加；相同键参数变化由既有 request hash 约束拒绝。租户范围由现有 Repository/Service 过滤。
- 重复看到 STARTED 时不再次调用，也不擅自把记录改成 UNKNOWN：该记录可能仍在另一个执行中，也可能是进程中断造成的悬而未决状态。本阶段返回安全的 `TOOL_EXECUTION_IN_PROGRESS`，需要后续受控恢复/人工对账流程。
- FAILED/UNKNOWN 不自动重试。外部工具即使在未来加入，也不能仅靠数据库账本保证 exactly-once；需要幂等接收方或查询对账机制。

## 7. 事务与可靠性边界

数据库节点使用短 Session 和现有 Service 事务。`load_request` 完成并关闭数据库 Session 后才进入异步 LLM 节点；LLM 调用期间没有持有数据库事务。工具执行登记与结果记录各自使用现有事务，工作流完成使用 expected_version/expected_state CAS。

在调用只读工具前重新验证 WorkflowExecution 仍处于本次 RUNNING 版本，以阻止可观察到的并发取消/转态后继续执行。此检查与登记不是同一个原子事务；工具仅是无副作用本地 Mock。PostgreSQL 并发和行锁保证尚未验证，不能外推为生产并发保证。

没有 checkpointer、后台 worker、lease 恢复或用户等待后的 resume。图执行进程退出后，业务状态仍保留在 WorkflowExecution/ToolExecution，但无法从图中间恢复。终态重复运行返回状态冲突，不再次调用 LLM/工具；面向用户的 HTTP 重放 API 和最终答复持久化尚未实现。

## 8. 安全与失败关闭

- Agent 入口只接受服务端 `TenantContext` 与 ServiceDeskRequest ID；请求正文和模型输出不能设置可信租户/请求人身份。读取同时租户过滤并校验 requester。
- Pydantic understanding Schema 拒绝额外字段；伪造 tenant_id、requester_id、tool_name 等输出不能到达工具路由。
- 权限字段仅是问题理解线索，不是授权；权限请求不调用状态工具或变更工具。
- 失败错误码不含原始员工输入、模型响应、密钥或 SDK 异常文本；工具异常只写固定安全错误码。
- Prompt Injection 测试验证越权请求产出非白名单软件标识时后端不会调用工具。Prompt 文案不是授权机制，安全边界由 schema、白名单和后端路由实现。

## 9. 文件清单

新增：

- `backend/app/agent/workflow.py`
- `backend/app/agent/tools/__init__.py`
- `backend/app/agent/tools/service_status.py`
- `backend/app/agent/tools/execution.py`
- `backend/tests/test_agent_workflow.py`
- `docs/knowledge/STAGE_3B_MILESTONE_2D1_3_INTERVIEW_NOTES.md`
- `docs/STAGE_3B_MILESTONE_2D1_3_REPORT.md`

修改：

- `backend/app/agent/factory.py`
- `pyproject.toml`
- `uv.lock`
- `README.md`
- `docs/IMPLEMENTATION_PLAN_V2.md`
- `docs/design/AGENT_DESIGN.md`

没有修改 ORM 模型或 0001/0002/0003 migration。

## 10. 测试与质量门禁

本轮最终实际执行：

```text
uv run pytest backend/tests --ignore=backend/tests/test_tool_execution_postgres.py -p no:cacheprovider -q
241 passed, 1 warning

uv run ruff check backend
All checks passed!

uv run ruff format --check backend
71 files already formatted

uv run mypy backend/app
Success: no issues found in 52 source files

uv lock --check
Resolved 76 packages in 2ms

git diff --check
通过（Git 提示既有工作文件中有 LF/CRLF 转换提醒）
```

新增 2D.1.3 定向测试 22 项通过，覆盖正常流程、澄清/缺失软件/低置信度/不支持软件/权限人工出口、非法/伪造字段/超时 LLM、工具成功/异常/错误服务标识、账本重放/参数冲突/STARTED 不重跑、跨租户读取隔离、注入输入、工作流并发状态变化、图状态字段与 Fake 工厂。工具重放测试用 `call_count` 证明函数只调用一次，并检查 SQLite 中 WorkflowExecution 与 ToolExecution 实际状态。

非 PostgreSQL 全套排除了 `test_tool_execution_postgres.py`。SQLite 不能验证 PostgreSQL 行锁、隔离级别、真实 0001→0003 migration 或并发 INSERT 竞态。本阶段没有运行那些验证。

唯一测试警告为 Alembic `path_separator` 尚未配置的弃用提示；该项与本阶段功能无关，未扩大修改范围。

## 11. 问题等级

- P0：未发现。
- P1：未发现阻止本阶段通过的问题。
- P2/已知限制：未持久化图 checkpoint；STARTED 记录需要后续受控对账；终态图重放不返回已保存的最终答复；无 API/演示 HTTP 入口；真实 PostgreSQL/供应商/IT 系统验证未做。这些限制已在 README 和架构文档中标明。

## 12. 简历证据与边界

当前可以写：

> 使用 LangGraph StateGraph 实现企业 IT 服务台单 Agent 诊断流程，串联 Pydantic 结构化理解、后端确定性白名单路由、本地只读服务状态模拟及 WorkflowExecution CAS；复用 ToolExecution 幂等账本实现成功结果重放与参数冲突拒绝，并通过 SQLite/Fake 测试验证异常和租户隔离边界。

不能写：真实企业工具集成、自动修改权限、HITL 审批及恢复、PostgreSQL 并发已验证、持久 checkpoint、LangGraph 进程重启恢复、真实模型调用已通过、RAG、MCP、Agent Evaluation、生产级多租户安全或 exactly-once。

## 13. 下一阶段建议：2D.1.4

先为 Ticket fallback 冻结一个窄场景：状态查询显示故障/未知或问题无法由白名单诊断时，创建一张最小 IT 支持工单；明确同租户幂等键、Ticket 与 WorkflowExecution 关联、事务失败回滚及不可重复创建。使用现有 Ticket 模型，先只做最小 Ticket Repository/Service 和 SQLite/Fake 测试；不加入通知、完整 SLA、前端、RAG、MCP、审批执行。PostgreSQL 实连仍作为独立环境验收，不用 SQLite 结果代替。
