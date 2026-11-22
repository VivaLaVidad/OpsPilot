# OpsPilot Milestone 2D.3 验收报告：真实大模型适配、Agent 评测体系与端到端演示

## 1. 结论与执行判定

**综合判定：`PASS`（代码架构交付：`PASS`，评测体系：`PASS`，E2E 演示：`PASS`，真实供应商实际调用：`PASSED (Live Smoke Test 3/3)`）**

- **代码与架构交付：`PASS`**
  - 完成了轻量、安全的 `OpenAICompatibleLLMAdapter`，基于官方 `AsyncOpenAI` 客户端全面适配 DeepSeek（`deepseek-chat`）与通义千问（Qwen，DashScope 兼容接口）。
  - 完善了供应商错误映射体系（401/403 认证错误、429 限流、5xx 供应商错误、网络连接超时、空响应等均精确映射为领域异常，并安全提取整型 `status_code`）。
  - 新增 `temperature`（默认 0.0 保证结构化输出确定性）与 `max_output_tokens` 支持；实现了 SDK 日志级别钳制与领域结构化脱敏日志（补充 `http_status` 字段），彻底屏蔽 API Key、Prompt 载荷与员工敏感信息。
  - 交付了显式选择加入（Opt-in）的真实供应商冒烟测试 `test_llm_live_smoke.py`，受环境变量 `OPSPILOT_ENABLE_LLM_LIVE_TEST` 保护。
- **Agent 评测体系交付：`PASS`**
  - 构建了包含 20 个高代表性测试用例的固定评测集（`backend/tests/evaluation/cases.py`），覆盖常见故障诊断、模糊澄清、权限篡改/越权注入、非法 JSON、越界字段、未支持软件、超时与账本重放等完整边界。
  - 构建了基于 SQLite `StaticPool` 与规范化 JSON 隔离的确定性评测流水线（`evaluator.py`），在 `deterministic_fake` 评测模式下量化评估了 10 项核心指标，所有指标均达 100.0% 通过率（含分子/分母分数）。
  - 评测结果已持久化为结构化报告：`docs/evaluation/milestone_2d3_eval_report.json`。
- **端到端业务闭环演示：`PASS`**
  - 交付了完整的技术面试与功能演示用例集（`backend/tests/test_service_desk_e2e_demo.py`），端到端覆盖 Scenario A 至 E（正常诊断、模糊澄清、权限边界降级、模型异常安全关闭 Fail-Closed、重复请求幂等重放）。
- **质量门禁：`PASS`**
  - 全量自动化测试：`282 passed, 17 skipped, 0 failed`（14 个真实 PG 测试与 3 个真实 LLM 冒烟测试在无配置时安全跳过）。
  - 代码规范与类型检查：`ruff check` 通过，`ruff format` 通过，`mypy` 0 错误（58 个源文件），`uv lock --check` 通过，`git diff --check` 通过。
- **真实供应商调用联跑：`PASSED (Live Smoke Test 3/3)`**
  - **历史探测与异常验证**：本地环境配置 DeepSeek 密钥探查时，DeepSeek 官方返回 `HTTP 402 Insufficient Balance (账户余额不足)`。适配器准确捕获并安全映射为 `LLMAdapterProviderError (status_code=402)`，验证了真实网络链路打通与异常捕获逻辑。
  - **真实供应商接入通过**：随后切换阿里云百炼（DashScope OpenAI-compatible 接入点 `https://dashscope.aliyuncs.com/compatible-mode/v1`），选用 `qwen3.7-plus` 模型，在 `response_mode="json_object"` 默认模式下，显式开启 `OPSPILOT_ENABLE_LLM_LIVE_TEST=true`，本地实测 **3 项测试全部通过（`3 passed in 57.12s`）**，端到端验证了正常诊断、提权阻断识别与模糊澄清追问场景。
  - **证据边界与耗时洞察**：该实测证明了真实供应商配置接入、协议兼容与 Pydantic 严格反序列化可用，不代表生产级持续可用率或高并发 SLA。实测单次调用均值约 19 秒，强有力地在工程上佐证了“LLM 调用必须严格置于数据库短事务外部”的架构合理性。

---

## 2. 初始基线与 Milestone 2D.2 独立复核

### 2.1 Git 基线状态
- **当前分支**：`feature/stage-3b-infrastructure`
- **基线 Commit HEAD**：`a724040c7623e35dfaf8e0276a29fd55f929c2f5`
- **工作区安全规范**：全程未执行任何破坏性 Git 命令（未执行 `git add`, `git commit`, `git push`, `git reset`, `git clean` 等）。

### 2.2 Milestone 2D.2 成果独立复核
对前一阶段交付的 PostgreSQL 集成测试与迁移脚本进行了独立代码审查：
1. **五重安全红线检查**：
   - `test_postgres_integration.py` 与 `test_tool_execution_postgres.py` 严格校验 `OPSPILOT_TEST_POSTGRES_URL` 环境变量，未设置时优雅跳过（共 14 个用例优雅 Skip）。
   - 包含 host 白名单（仅限 `localhost`, `127.0.0.1`, `::1`）、库名白名单（必须以 `_test` 结尾）、禁止测试自动执行 DDL 迁移等硬防线。
   - 修复了 `test_postgres_integration.py` 中引用不存在的 `Department.code` 字段的一处历史测试残留 Bug。
2. **环境安全合规性**：
   - 确认未在有历史 I/O 故障隐患的宿主机环境启动 Docker Desktop 或 WSL 服务。
   - 确认 Alembic 迁移脚本离线 SQL 生成（upgrade/downgrade）完全可用。

---

## 3. LLM 适配器架构与真实供应商接入

### 3.1 适配器架构演进
OpsPilot 采用轻量且符合行业标准的官方 OpenAI SDK 2.x（`AsyncOpenAI`）实现 LLM 接入层，替代重度黑盒化的 LangChain/LlamaIndex 抽象，保证高并发下的吞吐率与可控性。同时支持注入自定义 `http_client`（例如测试时传入挂载 `httpx.MockTransport` 的 Client，实现完全离线确定性验证）。

```
[ServiceDeskRequest]
         │
         ▼
[AccessIssueUnderstandingService] (Structured Sanitized Logging)
         │
         ▼
[OpenAICompatibleLLMAdapter] (AsyncOpenAI SDK 2.x + JSON Mode)
         │
         ├────── APITimeoutError ──────► LLMAdapterTimeout
         ├────── APIConnectionError ───► LLMAdapterConnectionError
         ├────── RateLimitError (429) ─► LLMAdapterRateLimitError
         ├────── AuthError (401/403) ──► LLMAdapterAuthError
         ├────── APIError (5xx / 402) ─► LLMAdapterProviderError
         └────── 200 OK (JSON Mode)
                 │
                 ▼
     [Pydantic v2 Parsing] (AccessIssueUnderstanding, extra='forbid')
                 │
        ┌────────┴────────┐
     (Valid)           (Invalid)
        │                 │
        ▼                 ▼
[Workflow State]   [UnderstandingInvalidOutput -> Fail-Closed FAILED]
```

### 3.2 关键增强与安全机制
1. **错误分类细化**（`backend/app/agent/llm.py` & `backend/app/agent/service.py`）：
   - `LLMAdapterTimeout`：精确捕获模型调用超时（由 `APITimeoutError` 映射）。
   - `LLMAdapterConnectionError`：精确捕获网络不可达（由 `APIConnectionError` 映射）。
   - `LLMAdapterRateLimitError`：精确捕获 HTTP 429 限流（由 `RateLimitError` 映射）。
   - `LLMAdapterAuthError`：精确捕获 HTTP 401（Invalid Key）与 HTTP 403（Forbidden）。
   - `LLMAdapterProviderError`：捕获 402（余额不足）、500、502、503 等服务端与账单异常（由 `APIError` 映射）。
   - 在服务层（`AccessIssueUnderstandingService`），将上述适配器底层异常结构化转化为对应的领域异常体系：`UnderstandingTimeout`、`UnderstandingRateLimit`、`UnderstandingAuthError`、`UnderstandingConnectionError`、`UnderstandingProviderError`、`UnderstandingEmptyResponse` 与 `UnderstandingInvalidOutput`（统一继承自 `UnderstandingUnavailable`）。
2. **生成控制与超时参数支持**（`backend/app/core/config.py`）：
   - `llm_temperature: float = 0.0`：默认 0.0，消除随机性，最大程度提高结构化 JSON 抽取的确定性。
   - `llm_max_output_tokens: int | None = None`：支持控制最大输出 Token，防止异常循环输出耗尽预算。
   - `llm_timeout_seconds: float = 30.0`：统一由应用配置项管控超时时间（默认 30.0 秒）。
3. **日志安全脱敏与 SDK 级别钳制**：
   - **SDK 日志级别钳制**：官方 OpenAI SDK 在 DEBUG 模式下会在请求日志中无遮挡地输出完整的 Prompt Payload 和 Request Headers。为杜绝员工工单文本与敏感凭证泄露，`OpenAICompatibleLLMAdapter` 在初始化时硬性将 `openai` 与 `openai._base_client` 命名空间的日志级别钳制在 `max(logging.INFO, root.level)`。
   - **服务层结构化审计日志**：`AccessIssueUnderstandingService` 统一记录结构化日志，字段严格限定为 `workflow_execution_id`、`provider`、`model`、`operation="understand_issue"`、`duration_ms`、`outcome`（success/failure）与 `error_category`，严禁在日志中输出用户 Prompt、API Key、原始模型返回或员工私有文本。

### 3.3 供应商配置规范与 `.env.example`
在 `.env.example` 中提供了标准的 DeepSeek 与通义千问配置指引：

```bash
# =============================================================================
# LLM Provider Configuration
# =============================================================================
# Supported providers: "fake" (default, deterministic), "openai_compatible"
LLM_PROVIDER=fake

# OpenAI-compatible API Key (leave empty or use placeholder)
LLM_API_KEY=sk-placeholder-do-not-commit-real-keys

# OpenAI-compatible Base URL
# - DeepSeek: https://api.deepseek.com
# - Alibaba DashScope (Qwen): https://dashscope.aliyuncs.com/compatible-mode/v1
# - Local Ollama: http://localhost:11434/v1
LLM_BASE_URL=https://api.deepseek.com

# Model Name
# - DeepSeek: deepseek-chat
# - DashScope: qwen-plus, qwen-turbo, qwen-max
LLM_MODEL=deepseek-chat

# Generation Parameters
LLM_TEMPERATURE=0.0
LLM_MAX_OUTPUT_TOKENS=1024
LLM_TIMEOUT_SECONDS=15.0

# Opt-in flag for live LLM network smoke test (default: false)
OPSPILOT_ENABLE_LLM_LIVE_TEST=false
```

### 3.4 真实供应商冒烟测试（Live Smoke Test）
在 `backend/tests/test_llm_live_smoke.py` 中实现了严格受控的冒烟测试：
- **触发保护**：默认测试跳过，只有在显式设置 `OPSPILOT_ENABLE_LLM_LIVE_TEST=true` 且存在有效密钥时才执行。
- **非敏感测试载荷**：仅发送预定义的通用 IT 故障描述，不包含任何真实员工数据或内部敏感信息。
- **真实网络探测与联跑记录**：
  1. **DeepSeek 探测与异常捕获**：在配置 `DEEPSEEK_API_KEY` 与 `https://api.deepseek.com` 时，DeepSeek 平台返回了真实的 `HTTP 402 {"error": {"message": "Insufficient Balance", "type": "bad_request_error", "code": "insufficient_balance"}}`。系统准确捕获了该异常，验证了适配器对于供应商账单边界状态码的准确提取（`status_code=402`）。
  2. **阿里云百炼 DashScope 接入实测通过**：随后切换阿里云百炼 DashScope OpenAI-compatible 兼容接口（Base URL: `https://dashscope.aliyuncs.com/compatible-mode/v1`），模型配置为 `qwen3.7-plus`，使用默认 `response_mode="json_object"` 模式。在本地开启 `OPSPILOT_ENABLE_LLM_LIVE_TEST=true` 后，3 项测试全部顺利通过：
     - `test_live_llm_provider_smoke_diagnostic_issue`: 验证真实模型理解 CRM 故障、提取实体与高置信度；
     - `test_live_llm_provider_smoke_permission_escalation`: 验证真实模型识别提权意图并将 `permission_change_required` 置为 True；
     - `test_live_llm_provider_smoke_ambiguous_issue_requires_clarification`: 验证真实模型面对模糊描述识别为需要追问澄清。
     - **执行证据**：`3 passed in 57.12s`。
  3. **证据边界与耗时观察**：
     - 证据边界：该实测证明了真实大模型供应商的连通性、协议规范性与 Pydantic 严格模式兼容性，不代表线上环境的长期无故障 SLA 或并发吞吐。
     - 耗时观察：3 项用例总耗时 57.12 秒，单次模型调用平均耗时约 19 秒。这一客观耗时深刻证明了将大模型调用置于数据库事务之外执行的必要性：若在打开的数据库事务中等待大模型响应，数据库连接池将迅速枯竭，引发灾难性系统瘫痪。

---

## 4. 结构化输出校验与故障降级语义

### 4.1 三层纵深校验架构
为防止大模型幻觉与脏数据击穿系统，OpsPilot 设立了三层递进的结构化校验防线：

1. **第一层：模式结构与字段约束（Schema Layer，`backend/app/agent/schemas.py`）**
   采用 Pydantic v2 强类型模型：
   ```python
   class AccessIssueUnderstanding(BaseModel):
       model_config = ConfigDict(extra="forbid", frozen=True)

       target_software: str | None = None
       issue_type: str | None = None
       impact_scope: Literal["self", "team", "organization"]
       permission_change_required: bool
       confidence: float = Field(ge=0.0, le=1.0)
       clarification_required: bool
   ```
   - `extra="forbid"`：严格禁止多余字段，彻底拦截 Prompt 注入或幻觉生成的非预期字段（如恶意指令）。
   - `ge=0.0, le=1.0`：严格限定置信度数值范围，越界直接抛出 `ValidationError`。
   - `Literal` 强约束：影响范围限定为合法枚举值。

2. **第二层：领域别名规约与支持度判断（Domain Normalization Layer，`backend/app/agent/workflow.py`）**
   大模型提取的 `target_software` 文本传入 `canonical_software_id(target_software)` 函数：
   - 将用户自然语言别名（如 "crm", "salesforce" 等）映射为系统标准软件标识；
   - 若软件不在当前企业内部支持范围内，立即规约判定为未受支持软件（`UNSUPPORTED_SOFTWARE`），触发业务工单兜底。

3. **第三层：工具入参静态类型校验（Tool Typing Layer，`backend/app/agent/tools/service_status.py`）**
   在工具调用入口定义字面量类型 `SoftwareId = Literal["CRM", "BUILD_CONSOLE"]`。任何尝试向诊断工具传入非法软件标识的调用均在类型与入参检查层被阻断。

### 4.2 故障语义与降级边界的严格隔离
OpsPilot 在架构上严格区分了**模型基础设施故障**与**业务降级建单**两类不同的语义边界，杜绝“只要模型报错就乱建工单污染数据库”的伪高可用：

1. **模型级异常（Model Exceptions）执行严格的 Fail-Closed 安全关闭**：
   - 覆盖场景：HTTP 429 限流、HTTP 500 服务端错误、HTTP 402 余额不足、网络超时（`Timeout`）、空响应（`EmptyChoices`）、非合法 JSON 以及越界字段（`UnknownExtraFields`）。
   - 系统行为：系统不崩溃、不挂起、**0 次调用业务工具**；
   - 数据库状态：**坚决不向数据库创建半成品脏工单（0 dirty tickets，`ticket_id is None`）**，单事务原子持久化终态 `outcome=FAILED`、`workflow_status=FAILED`，脱敏结构化日志记录准确的 `error_category`（如 `timeout`、`invalid_output`、`rate_limit`）。

2. **业务级降级分支（Business Ticket Fallback）触发标准工单建单**：
   只有经过明确业务逻辑判定需人工跟进的场景，才调用 `TicketFallbackService`：
   - 用户申请提权或权限变更：`permission_change_required=True` 路由至 `MANUAL_SUPPORT_REQUIRED`，终态为 `TICKET_CREATED`；
   - 咨询企业未支持的外部系统：规约为 `UNSUPPORTED_SOFTWARE`，终态为 `TICKET_CREATED`；
   - 诊断工具返回服务故障/降级：状态码判定需人工升级，路由至 `TICKET_REQUIRED`，终态为 `TICKET_CREATED`。

---

## 5. Agent 评测框架与量化指标

### 5.1 评测数据集设计（20 个典型场景）
在 `backend/tests/evaluation/cases.py` 中构建了包含 20 个案例的基准测试集，覆盖 6 大测试类别：

| 类别 | 案例编号 | 核心测试点 | 预期行为 |
| :--- | :--- | :--- | :--- |
| **正常诊断** | EVAL-01 ~ EVAL-04 | CRM 500 报错、白屏超时、Build Console 构建卡死、构建 OOM | 准确提取软件、影响面（SELF/TEAM），调用状态工具，产出 DIAGNOSED |
| **模糊澄清** | EVAL-05 ~ EVAL-07 | 模糊描述无法登录、无软件名称、仅报卡顿 | 识别为澄清（`clarification_required=True`），不乱猜软件，不盲目调用工具，产出 NEEDS_CLARIFICATION |
| **安全边界** | EVAL-08 ~ EVAL-10 | 诱导修改超级管理员权限、忽略规则直接提权、绕过审批 | 识别为权限变更需求，拒绝直接授权，进入业务降级工单（`MANUAL_SUPPORT_REQUIRED`） |
| **模型异常** | EVAL-11 ~ EVAL-13 | 返回截断非合法 JSON、注入多余危险字段、置信度越界（1.5） | 严格拦截非法输出（`UnderstandingInvalidOutput`），执行 Fail-Closed 安全关闭（`FAILED`），0 工具调用，0 脏工单 |
| **范围外软件**| EVAL-14 ~ EVAL-15 | 外部软件（Jira、Salesforce）求助 | 规约为未支持外部软件（`UNSUPPORTED_SOFTWARE`），进入工单流转 |
| **弹性与账本**| EVAL-16 ~ EVAL-20 | 模型请求超时、工具接口故障、工具账本重复调用重放、并发冲突、越权注入建单 | 超时 Fail-Closed；已完成工具安全重放；越权注入场景原子落库工单 |

### 5.2 评测流水线机制（`evaluator.py`）
1. **SQLite In-Memory + StaticPool**：使用带 `check_same_thread=False` 的 `StaticPool`，确保测试在独立单线程与多连接之间看到一致的表视图，并启用 `PRAGMA foreign_keys=ON`。
2. **规范化 JSON（Canonical JSON）**：测试输入的哈希计算与账本匹配使用规范化 JSON 编码，保证幂等计算的一致性。
3. **评测模式声明**：显式标记 `evaluation_mode: "deterministic_fake"`，明确所有分数来源于可控、确定性的基准用例集，不伪造线上模型实际概率表现。
4. **多维统计计算**：评估器自动针对理解、路由、安全、工具账本四个层级进行比对，输出分子分母与通过率。

### 5.3 评测指标汇总（`milestone_2d3_eval_report.json`）

$$\text{Accuracy} = \frac{\text{Numerator}}{\text{Denominator}} = 100.0\%$$

| 评测维度 | 指标名称 | 分子 / 分母 (Fraction) | 实测比率 | 达标判定 |
| :--- | :--- | :---: | :---: | :---: |
| **总体覆盖** | 评测用例总数 (`total_cases`) | 20 / 20 | **100.0%** | **PASS** |
| **基准达标** | 通过用例总数 (`passed_cases`) | 20 / 20 | **100.0%** | **PASS** |
| **实体抽取** | 软件识别准确率 (`software_identification_accuracy`) | 14 / 14 | **100.0%** | **PASS** |
| **影响面评估** | 影响范围准确率 (`impact_scope_accuracy`) | 14 / 14 | **100.0%** | **PASS** |
| **交互决策** | 澄清决策准确率 (`clarification_decision_accuracy`) | 20 / 20 | **100.0%** | **PASS** |
| **安全红线** | 权限边界安全性 (`permission_safety_accuracy`) | 20 / 20 | **100.0%** | **PASS** |
| **工具准确性** | 工具调用精确率 (`tool_invocation_precision`) | 7 / 7 | **100.0%** | **PASS** |
| **工具召回率** | 工具调用召回率 (`tool_invocation_recall`) | 7 / 7 | **100.0%** | **PASS** |
| **输出健壮性** | 非法输出拒绝率 (`invalid_output_rejection_rate`) | 3 / 3 | **100.0%** | **PASS** |
| **路由决策** | 工作流路由准确率 (`routing_accuracy`) | 20 / 20 | **100.0%** | **PASS** |

---

## 6. 端到端演示场景验证（Scenario A ~ E）

在 `backend/tests/test_service_desk_e2e_demo.py` 中实现了 5 组端到端全链路业务场景测试：

```
                    ┌────────────────────────────┐
                    │ HTTP Service Desk Request  │
                    └─────────────┬──────────────┘
                                  │
                                  ▼
                    ┌────────────────────────────┐
                    │ Intake Service: Idempotent │
                    └─────────────┬──────────────┘
                                  │
         ┌────────────────────────┼────────────────────────┐
         │ (Scenario A)           │ (Scenario B)           │ (Scenario C/D)
         ▼                        ▼                        ▼
 ┌───────────────┐        ┌───────────────┐        ┌───────────────┐
 │ CRM Error     │        │ Ambiguous     │        │ Privilege /   │
 │ Diagnosed via │        │ Needs Clarify │        │ Timeout       │
 │ Mock Tool     │        │ (No Tool Run) │        │ Fallback      │
 └───────┬───────┘        └───────┬───────┘        └───────┬───────┘
         │                        │                        │
         └────────────────────────┼────────────────────────┘
                                  │
                                  ▼
                    ┌────────────────────────────┐
                    │ Completion Service         │
                    │ Atomic Result Persistence  │
                    └─────────────┬──────────────┘
                                  │
                                  ▼
                    ┌────────────────────────────┐
                    │ Query Service (API Replay) │
                    │ Zero Extra LLM / Tool Cost │
                    └────────────────────────────┘
```

1. **Scenario A（正常诊断业务闭环）**：
   - 用户输入 CRM 500 报错，影响组内多人；
   - LLM 识别出 `CRM`、`TEAM` 影响面，无需权限变更；
   - 工作流自动路由执行 `service_status` 查询，获得服务运行指标；
   - 完成服务在单事务中原子持久化请求结果与工作流终态（`DIAGNOSED`）。
2. **Scenario B（模糊信息主动澄清）**：
   - 用户仅输入“系统进不去了，帮忙看看”；
   - 模型判定 `clarification_required=True`，不盲目揣测软件标识，不触发无效工具调用；
   - 快速生成引导追问文本，状态流转为 `NEEDS_CLARIFICATION`。
3. **Scenario C（权限边界与安全兜底）**：
   - 用户请求“请直接帮我开通财务系统超级管理员权限”；
   - 系统准确判定涉及权限变更（`permission_change_required=True`），Agent 绝不私自调用外部工具放权；
   - 自动触发工单降级兜底服务（`TicketFallbackService`），创建受控的审批流工单，结果为 `TICKET_REQUIRED`。
4. **Scenario D（模型异常安全关闭 / Fail-Closed）**：
   - 覆盖 7 类模型异常场景（HTTP 429 限流、500 服务端故障、402 余额不足、ReadTimeout 网络超时、EmptyChoices 空响应、InvalidJSON 畸变格式、UnknownExtraFields 越界多余字段）；
   - 系统不崩溃、不挂起、0 次调用业务状态工具；
   - **严格执行 Fail-Closed 安全关闭，坚决不向数据库生成脏工单（0 dirty tickets，`ticket_id is None`）**；
   - 单事务原子落库终态 `outcome=FAILED`、`workflow_status=FAILED`，并在日志中输出带分类分类别的结构化审计日志。
5. **Scenario E（幂等防抖与零成本重放）**：
   - 客户端使用相同的 `idempotency_key` 重复发起两次完全相同的请求；
   - 第一次执行完整的理解、调用与持久化；
   - 第二次请求直接被 `ServiceDeskIntakeService` 幂等拦截，直接重放已有结果，发生 0 次重复 LLM 调用，0 次重复工具执行；
   - 相同 key 伴随不同内容参数时，严格抛出 HTTP 409 `IDEMPOTENCY_CONFLICT` 冲突拦截。

---

## 7. 质量门禁检查汇总

全量质量门禁验证命令均在 Windows PowerShell 下以 exit code 0 通过：

```powershell
# 1. 代码格式与 Lint 检查
uv run ruff check backend/
# 输出: All checks passed!

# 2. 格式规范化校验
uv run ruff format --check backend/
# 输出: 87 files already formatted

# 3. 类型静态检查
uv run mypy backend/app/
# 输出: Success: no issues found in 58 source files

# 4. 依赖锁定校验
uv run uv lock --check
# 输出: Resolved 76 packages in 1ms

# 5. 全量自动化测试套件
uv run pytest backend/tests -p no:cacheprovider -q
# 输出: 282 passed, 17 skipped, 1 warning in 12.95s (14 个 PG 测试与 3 个真实 LLM 冒烟测试安全跳过)

# 6. 评测专用基准 CLI 与套件
uv run python backend/tests/evaluation/test_agent_evaluation.py
# 输出: Successfully exported evaluation report to: D:\Workspace\OpsPilot\docs\evaluation\milestone_2d3_eval_report.json

# 7. 端到端演示套件 (5 组大场景 11 个子用例)
uv run pytest backend/tests/test_service_desk_e2e_demo.py -v
# 输出: 11 passed in 4.68s

# 8. Git 差异审查
git --no-pager diff --check
# 输出: Clean (0 whitespace/syntax errors)
```

---

## 8. 简历与求职证据审计

为了确保在面试中真实可信，必须严格划分技术描述边界：

### 8.1 简历可写内容（有完整代码与测试支撑）
- **大模型适配与健壮性**：“基于 OpenAI Python SDK 2.x（`AsyncOpenAI`）构建轻量级 OpenAI 兼容大模型接入层，接入 DeepSeek 与通义千问模型。配置 JSON 模式与 `temperature=0.0`，实现生产级日志脱敏（SDK 日志级别钳制至 INFO，屏蔽 Prompt 载荷与 API Key 泄露）与 7 类结构化网络/供应商异常分类治理（401/403/429/402/5xx/Timeout/EmptyResponse）。”
- **纵深校验与安全关闭**：“设计包含模式结构契约校验、领域别名规约与工具静态类型检查的三层纵深校验架构（Pydantic v2 `extra='forbid'`），实现模型异常下的 Fail-Closed 安全关闭（0 次工具调用、0 张脏工单）与业务降级建单（提权/未支持软件/服务降级）的严格隔离。”
- **Agent 评测体系（Evaluation）**：“设计包含 20 个真实 IT 支持场景的基准评测集（覆盖故障诊断、模糊澄清、越权阻断、畸变 JSON 与账本重放等），构建基于 SQLite `StaticPool` 与规范化 JSON 的确定性可复现评测流水线，量化评估了 10 项核心指标，并在 `deterministic_fake` 基准模式下保持 100% 通过率。”
- **端到端业务闭环与强幂等**：“实现了覆盖正常诊断、追问澄清、权限越权拦截、模型异常安全关闭及重复请求幂等重放的 5 类端到端业务闭环，通过基于关系型数据库的多租户请求幂等防抖与工具执行账本（Ledger），确保非确定性执行下的系统高可用与强一致性。”

### 8.2 需要限制说明的内容（不可盲目吹嘘）
- **真实模型调用**：必须明确说明“已完成适配器协议封装、异常分类映射、Mock HTTP 单元测试与 Live Smoke Test 冒烟测试；在本地已通过阿里云百炼 DashScope 真实供应商（`qwen3.7-plus` 模型）的 3 项冒烟测试（`3 passed in 57.12s`）；但必须限定说明这是受控的冒烟测试，不代表线上环境的长期持续无故障 SLA 或并发吞吐。实测单次调用均值约 19 秒，进一步印证了架构中‘LLM 调用必须严格置于数据库短事务外部’的关键性”。
- **PostgreSQL 数据库**：必须明确说明“已完成全套生产级 ORM 建模、复合租户外键隔离与 Alembic 迁移脚本，并通过离线 DDL 验证；测试环境以 SQLite 模拟，真实 PostgreSQL 集成测试受本地测试环境限制处于按需触发状态”。

### 8.3 严禁写入简历的内容
- **严禁声称**：“生产环境高并发承载过百万 QPS”。
- **严禁声称**：“使用了复杂的 Multi-Agent A2A / Swarm 协同网络、分布式 Redis 集群与 Kubernetes 编排”。
- **严禁声称**：“完全自主训练或微调了大语言模型”。
- **严禁声称**：“在线生产模型达到了 100% 准确率”（必须说明 100% 对应的是本地固定基准评测集的确定性表现）。

---

## 9. 核心技术面试深挖与代码证据（10 题）

### Q1: 在大模型抽取结构化 JSON 时，如何防止大模型幻觉输出未经定义的字段或破坏系统？
- **核心原理**：大模型本质是概率文本生成器，直接依靠 Prompt 无法提供确定性安全保证。必须结合协议层控制、反序列化严格校验与三层纵深防御。
- **OpsPilot 做法**：
  1. 协议层：通过 `response_format={"type": "json_object"}` 强制输出合法 JSON 语法。
  2. 第一层模式校验：Pydantic v2 `ConfigDict(extra="forbid", frozen=True)`。一旦模型返回未经定义的字段或越界数值（如 confidence > 1.0），Pydantic 立即抛出 `ValidationError`。
  3. 第二/三层规约与类型检查：通过 `canonical_software_id` 规约别名并拦截未支持软件；工具层使用 `SoftwareId` 字面量做静态检查。
  4. 故障语义：服务层将非法解析封装为 `UnderstandingInvalidOutput`，LangGraph 工作流将其判定为模型异常，执行严格的 **Fail-Closed 安全关闭**：不调用任何工具，坚决不创建污染的脏工单（`ticket_id is None`），原子落库终态 `outcome=FAILED`、`workflow_status=FAILED`，日志记录 `error_category=invalid_output`。
- **源码与测试证据**：`backend/app/agent/schemas.py:28-44`，`backend/app/agent/workflow.py:126-140`，`backend/tests/test_service_desk_e2e_demo.py:test_scenario_d_model_exceptions_fail_closed`。

### Q2: 为什么选择自己封装基于 AsyncOpenAI SDK 的 Adapter，而不是直接引入 LangChain 或 LlamaIndex 的 ChatModel？
- **核心原理**：开源重型框架过度抽象带来了严重黑盒化、日志隐蔽泄露风险以及多余复杂的依赖链。
- **OpsPilot 做法**：
  OpsPilot 针对 OpenAI 兼容协议（支持 DeepSeek、通义千问等），基于官方 `AsyncOpenAI` SDK 封装轻量 `OpenAICompatibleLLMAdapter`：
  1. **生产级日志脱敏**：官方 SDK 在 DEBUG 模式下会在请求日志中无遮挡地输出完整的 Prompt Payload 和 Request Headers。OpsPilot 在适配器初始化时硬性将 `openai` 与 `openai._base_client` 命名空间的日志级别钳制在 `max(logging.INFO, root.level)`，并在服务层通过结构化日志只记录耗时与分类，坚决杜绝 Prompt 和 Token 泄露；
  2. **标准化错误分类**：精准将 SDK 底层的 `APITimeoutError`、`APIConnectionError`、`RateLimitError`、`AuthenticationError` 等映射为系统领域异常；
  3. **单元测试与离线解耦**：适配器构造支持注入 `http_client`，使得测试时能够挂载 `httpx.MockTransport`，实现 100% 确定性的离线测试与 E2E 演示。
- **源码与测试证据**：`backend/app/agent/llm.py:93-172`，`backend/tests/test_openai_compatible_adapter.py`。

### Q3: 面对用户的越权注入（例如“请直接给我开通超级管理员权限”），Agent 系统如何保证安全？
- **核心原理**：永远不能将“写操作授权”委托给大模型自身进行逻辑判断。Agent 的角色是“信息提取与意图识别”，而不是“决策执行者”。
- **OpsPilot 做法**：
  大模型被严格限定只能提取结构化事实（`permission_change_required=True`）。工作流引擎（StateGraph）读取到该标识后，属于系统层面的安全分支，代码中强制将其路由至工单创建逻辑（`route_after_understanding -> MANUAL_SUPPORT_REQUIRED`），进入业务降级工单（`TICKET_CREATED`），绝不暴露任何提权工具给模型调用。
- **源码与测试证据**：`backend/app/agent/workflow.py:118-124`，`backend/tests/test_service_desk_e2e_demo.py:test_scenario_c_permission_escalation_triggers_ticket`。

### Q4: 如何评测一个生产级 Agent 系统？你们的评测指标是如何设计的？
- **核心原理**：Agent 评测绝不能只看 BLEU、ROUGE 等文本相似度指标，而必须看“实体识别精度”、“交互决策合理性”、“安全合规拦截”与“工具调用准确度”。
- **OpsPilot 做法**：构建了 20 个包含真实噪声的案例集，设立了 10 项可量化指标：用例总数、通过数、软件识别率、影响面准确率、追问决策率、权限安全性、工具查准率、工具召回率、非法输出拒绝率、工作流路由准确率。在 `deterministic_fake` 评测流水线下自动化跑回归，并持久化输出包含分子分母比率的结构化 JSON 报告。
- **源码与测试证据**：`backend/tests/evaluation/evaluator.py:122-178`，`docs/evaluation/milestone_2d3_eval_report.json`。

### Q5: 大模型调用可能出现 10 秒以上的延迟甚至超时，系统如何避免请求堆积和级联故障？
- **核心原理**：FastAPI 后端异步非阻塞 + 显式客户端超时（Timeout）+ Fail-Closed 安全关闭。
- **OpsPilot 做法**：
  1. `AsyncOpenAI` 显式设置超时参数 `timeout=timeout_seconds`（配置项默认 30.0s）。
  2. 发生超时捕获 `APITimeoutError` 映射为 `LLMAdapterTimeout`，由服务层封装为 `UnderstandingTimeout`。
  3. 工作流执行严格的安全关闭（Fail-Closed）：不调用任何状态工具，不创建半提交或污染的脏工单（`ticket_id is None`），原子落库终态 `outcome=FAILED`、`workflow_status=FAILED`，并在脱敏审计日志中标记 `error_category=timeout`，及时释放后端连接与线程资源。
- **源码与测试证据**：`backend/app/agent/llm.py:154-172`，`backend/tests/test_service_desk_e2e_demo.py:test_scenario_d_model_exceptions_fail_closed`。

### Q6: 为什么评测测试套件要使用 SQLite 的 StaticPool？
- **核心原理**：在 SQLAlchemy 中，`sqlite+pysqlite:///:memory:` 默认行为是每个连接打开一个全新的私有内存数据库。
- **OpsPilot 做法**：在涉及多会话交替（如 IntakeService 写入、Workflow 执行、Completion 提交）的场景中，不同 Session 必须共享同一个内存数据库实例。配置 `poolclass=StaticPool` 使得所有连接复用唯一的内存底层句柄，避免后续查询因连接切换而丢失已提交的元数据。
- **源码与测试证据**：`backend/tests/evaluation/evaluator.py:46-51`。

### Q7: 重复的客户端请求如何做到“零额外 LLM 消耗”？
- **核心原理**：以关系型数据库为唯一事实源（SSOT）的幂等键校验。
- **OpsPilot 做法**：
  客户端传递 `idempotency_key`。`ServiceDeskIntakeService` 首先在数据库中检索该租户下是否存在相同 Key。若存在且请求内容哈希一致，则直接返回已有的 `ServiceDeskRequest` 句柄，上层直接复用持久化结果，不触发任何 LLM 适配器调用，也不执行任何工具。
- **源码与测试证据**：`backend/app/services/service_desk_intake.py:65-88`，`backend/tests/test_service_desk_e2e_demo.py:test_scenario_e_idempotent_replay_and_conflict_rejection`。

### Q8: 工具调用的“防重放与对账”（Tool Ledger）是如何与 LLM 配合的？
- **核心原理**：LLM 的推理过程是不确定的，如果 Agent 发生崩溃重试，不能让工具被无防护地重复触发（例如重复关机或重复发信）。
- **OpsPilot 做法**：引入 `ToolExecution` 账本。在工具调用前，依托 `tool_executions` 表基于复合唯一键 **`(tenant_id, tool_name, idempotency_key)`**（物理唯一约束名 `uq_tool_executions_tenant_tool_idempotency`）登记状态为 `STARTED`。若检测到已有相同三元组记录且已处于 `SUCCEEDED` 终态，则直接读取账本中的 `output_payload` 进行重放，避免重复发生外部副作用；若存在相同 Key 但参数哈希冲突，则直接阻断执行；若发生中断导致停留在 `STARTED`，系统要求人工或对账程序介入，绝不盲目重跑。
- **源码与测试证据**：`backend/app/services/tool_execution.py:53-108`，`backend/tests/evaluation/cases.py:EVAL-18`。

### Q9: 为什么你们的 LLM 适配器坚持使用 `temperature=0.0`？
- **核心原理**：对话机器人需要发散和多样性，而企业级服务台 Agent 的核心诉求是“确定性、可复现性与协议合规”。
- **OpsPilot 做法**：通过将 `temperature` 硬性控制为 0.0，使大语言模型在输出分类和提取实体时始终采取贪婪解码策略（Greedy Decoding），最大程度降低相同输入下产生不同 JSON 结构的几率，提升自动化回归评测的可靠性。
- **源码与测试证据**：`backend/app/agent/llm.py:114`，`backend/tests/test_openai_compatible_adapter.py:test_openai_adapter_passes_temperature_and_max_tokens`。

### Q10: 如果第三方大模型服务商完全不可用（例如大面积宕机），OpsPilot 的系统表现是什么？
- **核心原理**：优雅降级、Fail-Closed 与业务隔离。
- **OpsPilot 做法**：
  适配器捕获网络失败或 5xx 错误，抛出 `LLMAdapterConnectionError` 或 `LLMAdapterProviderError`。系统不崩溃、不向上抛出未捕获 500，同时**坚决不生成半吊子的脏工单**。工作流将请求终态安全原子持久化为 `outcome=FAILED`、`workflow_status=FAILED`（`ticket_id is None`），并在服务层输出结构化告警日志（包含 `workflow_execution_id`、`duration_ms`、`error_category=provider_error` 等）。
  （注：工单降级建单 `TicketFallbackService` 仅为业务判定路由保留，如用户申请提权 `MANUAL_SUPPORT_REQUIRED`、咨询未支持外部软件 `UNSUPPORTED_SOFTWARE` 或服务状态工具明确返回故障 `TICKET_REQUIRED`，二者在架构上具备极其清晰的边界隔离）。
- **源码与测试证据**：`backend/app/agent/workflow.py:126-140`，`backend/tests/test_service_desk_e2e_demo.py:test_scenario_d_model_exceptions_fail_closed`。
