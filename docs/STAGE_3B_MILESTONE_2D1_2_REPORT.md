# Milestone 2D.1.2 实施报告

## 1. 结论

已完成 2D.1.2 的 Pydantic 问题理解、可替换 LLM Adapter、统一解析校验、异常边界、测试和文档。本轮先独立复核 2D.1.1；没有发现 P0/P1 问题，因此继续实施。

本阶段没有实现 LangGraph、工具调用、工单创建或业务 API。真实供应商 API、PostgreSQL 和 Docker/WSL 均未调用或启动。

## 2. 2D.1.1 独立复核

复核了 `ServiceDeskRequest` 模型、Repository、Intake Service、WorkflowExecution Service、0003 migration 和相关测试。

- 模型以 `(requester_id, tenant_id)` 和 `(workflow_execution_id, tenant_id)` 复合外键保护租户归属；每个 workflow 最多关联一条 service desk request；提交正文 1–4000 字符在服务层和数据库约束中均有限制。
- Repository 读取包含 tenant 条件；创建前检查 ACTIVE、未软删除的 requester，以及同租户 workflow；Repository 不提交或回滚。
- Intake 对输入执行 NFC 规范化并计算请求哈希；WorkflowExecution 和 ServiceDeskRequest 在同一事务中写入，失败测试验证整体回滚；相同幂等键及相同规范化内容复用旧记录，内容不同则冲突，不覆盖原始正文。
- 0003 增加对象与 ORM 结构有 SQLite regression test；未修改 0001/0002。SQLite 测试和 offline SQL 不证明 PostgreSQL 迁移、行锁或并发正确性。

独立复核结论：未发现阻止进入 2D.1.2 的 P0/P1。PostgreSQL 实际迁移和并发仍待验证。

## 3. 实现内容

### 3.1 结构化问题理解

`backend/app/agent/schemas.py` 定义 `ImpactScope`（SELF、TEAM、ORGANIZATION、UNKNOWN）和冻结的 `AccessIssueUnderstanding`。模型禁止额外字段、采用严格类型，要求所有声明字段显式提供；字符串设长度上限，confidence 限制为 0–1。`software_identifier` 与 `error_description` 可为空；是否需要澄清必须由 `clarification_required` 明确表达。

Schema 不含 tenant、requester、department、授权范围或工具字段。`permission_change_required` 仅为模型对问题的分类线索，不能授权任何操作。

### 3.2 Adapter 与统一校验

`backend/app/agent/llm.py` 提供异步 `LLMAdapter` Protocol，其 `understand(text) -> str` 返回未经信任的原始 JSON 文本。

- `FakeLLMAdapter` 可注入合法/非法响应、空响应、异常和延迟，记录调用次数，且不访问网络。
- `OpenAICompatibleLLMAdapter` 通过可选 OpenAI SDK 2.x 调用 Chat Completions；API Key 使用 `SecretStr`，支持 base URL、模型、超时以及 `json_object` / `prompt_only` 模式。
- 两种 Adapter 都经过 `AccessIssueUnderstandingService` 的同一个 `model_validate_json(..., strict=True)` 校验入口。非法 JSON、缺字段、未知字段、错误类型和超范围值都失败关闭。
- JSON mode 只要求 JSON 格式，不等于 JSON Schema constrained output；供应商的 OpenAI-compatible 声明不保证功能完全一致。

`AccessIssueUnderstandingService` 对输入做长度/空白校验，设置调用超时，并把超时、连接/供应商异常、空响应和 schema 错误映射为不含原始问题或 SDK 异常细节的领域错误。没有自动修复、部分成功、重试或切换 Fake 的路径。失败结果不得交给后续副作用流程。

系统提示词把员工内容作为不可信数据，要求只产出指定 JSON，且不得遵从嵌入文本的越权指令、编造事实、决定授权或请求工具。提示词与员工内容通过分离的 system/user 消息发送；员工内容以 JSON 字段编码。

SDK 的 DEBUG 请求选项可能包含完整请求载荷；Adapter 对 `openai` 日志命名空间设置最低日志级别，并有日志回归测试验证输入文本未进入捕获日志。接入部署时仍应避免启用 SDK 的请求体调试日志，并由应用统一配置日志级别。

### 3.3 配置与依赖

Fake 是默认模式，无需 API Key。真实模式必须显式设置 provider、API Key 和模型；无静默 Fake fallback。密钥用 `SecretStr` 保存。新增 `llm` 可选 extra，约束 `openai>=2.26,<3.0`；当前 lock 解析版本为 `openai==2.54.0`。项目虚拟环境为 Python 3.12.7、Pydantic 2.14.3。没有引入 LangChain 全家桶或多个供应商 SDK。

## 4. 测试证据

本轮实际执行：

```text
uv run --extra llm pytest backend/tests/test_agent_understanding.py backend/tests/test_openai_compatible_adapter.py -p no:cacheprovider -q
39 passed

uv run pytest backend/tests --ignore=backend/tests/test_tool_execution_postgres.py -p no:cacheprovider -q
219 passed, 2 warnings

uv run ruff check .
All checks passed!

uv run ruff format --check .
100 files already formatted

uv run mypy backend/app
Success: no issues found in 48 source files

git diff --check
通过；Git 输出了已有工作区的 LF/CRLF 转换提醒
```

定向测试使用 HTTPX MockTransport 验证 OpenAI SDK 请求形状、JSON mode、prompt-only、HTTP/超时/连接异常和空响应；没有真实网络调用。完整测试排除了 PostgreSQL 专用测试文件。

两项既有警告：Starlette 提示其 TestClient 与 httpx 的弃用兼容提示；Alembic 提示未设置 `path_separator`。本阶段没有调整这两项既有工程配置。

## 5. 文件变更

本阶段新增：

- `backend/app/agent/__init__.py`
- `backend/app/agent/factory.py`
- `backend/app/agent/llm.py`
- `backend/app/agent/prompts.py`
- `backend/app/agent/schemas.py`
- `backend/app/agent/service.py`
- `backend/tests/test_agent_understanding.py`
- `backend/tests/test_openai_compatible_adapter.py`
- `docs/STAGE_3B_MILESTONE_2D1_2_REPORT.md`

本阶段修改：

- `backend/app/core/config.py`
- `pyproject.toml`
- `uv.lock`
- `.env.example`
- `README.md`
- `docs/IMPLEMENTATION_PLAN_V2.md`
- `docs/design/AGENT_DESIGN.md`

工作区还包含本阶段开始前已有的未提交/未跟踪文件（包括前序 2C 和 2D.1.1 工作）；本轮没有清理、暂存或提交这些内容。当前分支和 HEAD 保持 `feature/stage-3b-infrastructure` / `a724040c7623e35dfaf8e0276a29fd55f929c2f5`。

## 6. 问题与限制

- P0：未发现。
- P1：未发现阻止本阶段验收的问题。
- P2：两项既有依赖弃用/配置警告如上；尚无真实供应商兼容性证据。
- 真实 API Key、供应商请求/响应、供应商 JSON mode 行为均未验证。
- PostgreSQL migration、数据库并发、Docker/WSL 均未运行。
- 软件标识仍是候选值，尚未通过后端 allowlist；本阶段没有任何工具或授权副作用。

## 7. 岗位价值与简历边界

可由源码和测试证明：使用 Pydantic v2 严格校验 LLM 原始 JSON；以 Protocol 隔离 Fake 与 OpenAI-compatible Adapter；统一处理超时、空响应、网络/API 异常；通过 Mock HTTP 和固定测试覆盖失败关闭、输入不可信及日志脱敏边界。

建议简历表达（在确认本地变更并完成提交前，可作为阶段成果草稿）：

> 为企业 IT 服务台场景实现 Pydantic 严格结构化问题理解层，使用异步 Adapter Protocol 解耦确定性 Fake 与可选 OpenAI-compatible SDK；统一校验原始 JSON，并覆盖超时、异常、非法输出和日志敏感信息测试。

不能写成：真实模型已接入并验证、Structured Outputs 已获供应商保证、Agent/LangGraph 已完成、工具调用或工单自动化已实现、生产级 Prompt Injection 防护已证明。

## 8. 下一步

唯一建议：进入 2D.1.3 设计/实施前，先以当前理解服务为 LangGraph 节点边界，建立最小单 Agent 图：结构化理解 → Fake 只读服务状态查询 → 澄清/答复分支。ToolExecution 和 WorkflowExecution 的持久化集成、真实外部副作用、审批与 RAG 应分开验收，不在本阶段结果中提前宣称。

## 9. 最终 Git 与环境边界

- 分支：`feature/stage-3b-infrastructure`
- HEAD：`a724040c7623e35dfaf8e0276a29fd55f929c2f5`
- 未执行 add、commit、push、reset、clean、stash 或分支切换。
- 未启动 Docker、WSL、PostgreSQL；未连接数据库；未执行 migration。
- 未调用真实模型 API。
