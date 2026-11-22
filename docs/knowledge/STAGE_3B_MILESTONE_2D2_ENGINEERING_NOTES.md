# Milestone 2D.2 工程笔记与面试复盘：PostgreSQL 架构与高并发事务

本篇工程笔记记录了 OpsPilot 在 Milestone 2D.2（PostgreSQL 真实集成与并发验证）阶段的核心技术决策、底层机制分析以及面向高阶后端 / AI Agent 架构师岗位的面试话术与代码证据。

---

## 一、核心架构深度剖析

### 1. 为什么“复合租户外键”是多租户系统的最强防线？

#### 传统方案的缺陷
在绝大多数 SaaS 或多租户系统中，开发者往往只在表上建单个字段的外键（如 `requester_id REFERENCES users(id)`），然后在 ORM 或业务代码中手动拼接 `WHERE tenant_id = :tenant_id`。
**致命隐患**：一旦开发人员在编写某个查询、更新或跨表关联时遗漏了 `tenant_id` 条件，或者某个批量导入脚本写错了逻辑，租户 A 的工单就可能直接关联到租户 B 的用户或部门，导致严重的数据越权和合规事故。

#### OpsPilot 的设计：复合租户外键（Composite Tenant FK）
在 OpsPilot 中，关键业务表（`tickets`, `workflow_executions`, `service_desk_requests`, `tool_executions`）均强制引入复合外键：
```sql
CONSTRAINT fk_tickets_requester_tenant_users 
FOREIGN KEY (requester_id, tenant_id) 
REFERENCES users (id, tenant_id) 
ON DELETE RESTRICT
```
为了支持这一设计，被引用的父表必须建立复合唯一约束：
```sql
CONSTRAINT uq_users_id_tenant UNIQUE (id, tenant_id)
```

#### 内核执行机制
当应用层发起写操作时，PostgreSQL 内核在执行外键检查阶段，会同时对 `(requester_id, tenant_id)` 二元组在被引用的唯一索引中进行查找。
- 即使 `requester_id` 在 `users` 表中真实存在，只要它的 `tenant_id` 与当前记录的 `tenant_id` 不一致，二元组查找必然失配。
- PostgreSQL 立即在数据库底层阻断写入，抛出 `foreign_key_violation`（SQLSTATE 23503）。
- **结论**：数据隔离不再依赖于“每个程序员永远不写 Bug”，而是由关系数据库内核强行兜底。

---

### 2. 高并发下的请求与工单幂等设计

#### 唯一键 + SAVEPOINT 范式
很多系统使用 Redis `SETNX` 做分布式锁来实现接口幂等，但在高可靠后端场景中，这往往带来分布式事务的不一致（如 Redis 成功但写库失败、Redis 键过期过早导致并发重入）。

OpsPilot 坚持以**关系数据库作为唯一的事实源（Single Source of Truth）**：
1. **表级唯一约束**：`workflow_executions` 上建立 `(tenant_id, idempotency_key)` 唯一索引；`service_desk_requests` 建立 `(tenant_id, workflow_execution_id)` 唯一索引。
2. **PostgreSQL 的事务中止特性**：在 PostgreSQL 中，如果在一个长事务中执行 SQL 触发了唯一约束冲突，该事务会被内核标记为 `ABORTED`（当前事务无法继续执行任何 SQL，必须回滚）。
3. **SAVEPOINT 优雅解法**：
   在 `WorkflowExecutionService` 与 `TicketFallbackService` 中，写入操作被包裹在 `session.begin_nested()` 中：
   ```python
   try:
       with self._session.begin_nested():  # 底层执行 SAVEPOINT
           row = repository.create(...)
   except IntegrityError as error:
       # SAVEPOINT 回滚，外层事务依然完好！
       if not repository.is_idempotency_constraint_violation(error):
           raise
       winner = repository.get_by_idempotency_key(idempotency_key)
       if winner.request_hash != request_hash:
           raise IdempotencyConflict  # 相同 Key，不同内容，抛 409
       return _receipt(winner, created=False)  # 相同 Key，相同内容，安全重放
   ```
   **优势**：在毫秒级并发竞争下，败者线程可以干净地回退到嵌套事务前，重新读取胜者的数据并校验哈希，既保证了强一致性，又避免了外部锁组件的维护成本。

---

### 3. Workflow 状态机：原子 CAS（乐观锁）

#### 业务痛点
工作流的状态（`QUEUED` → `RUNNING` → `SUCCEEDED` / `FAILED` / `WAITING_USER`）绝不能发生并发竞争下的重复执行或状态倒退。

#### 实现方式
在 `WorkflowExecutionRepository.transition()` 中，采用带有版本检查的原子 SQL：
```python
statement = (
    update(WorkflowExecution)
    .where(
        WorkflowExecution.id == execution_id,
        WorkflowExecution.tenant_id == self._tenant_id,
        WorkflowExecution.version == expected_version,
        WorkflowExecution.state == expected_state,
    )
    .values(
        state=target_state,
        version=WorkflowExecution.version + 1,
        error_code=error_code,
    )
    .execution_options(synchronize_session=False)
)
result = self._session.execute(statement)
if getattr(result, "rowcount", None) != 1:
    return None  # CAS 失败，说明已被其他线程更新或版本已前移
```

#### PostgreSQL 行级排他锁（Row Exclusive Lock）机制
- 两个线程并发执行该 `UPDATE` 语句时，PostgreSQL 内核会对该行加行排他锁。
- 线程 1 获得锁，比对条件成功，修改数据，`version` 升至 2，释放锁。
- 线程 2 随后获得锁并重新评估 WHERE 子句；此时发现当前数据行的 `version` 为 2，不满足 `version = 1`，因此不更新任何行（`rowcount = 0`）。
- 这一机制完全由单条 SQL 原语保证，无需显式 `SELECT FOR UPDATE` 造成的长锁等待。

---

### 4. Agent 系统的事务与长连接隔离

#### 黄金准则：LLM 调用绝不跨数据库事务
调用大模型接口（LLM Adapter）通常需要 1~10 秒甚至更长的网络延迟。如果在 HTTP 请求进入时开启数据库事务，并一直持有到 LLM 返回，会导致：
1. 数据库连接池极速耗尽（Connection Pool Starvation）。
2. 被锁定的行长时间无法被其他查询访问，引发系统雪崩。

#### OpsPilot 的三段式执行模型
1. **Intake 阶段（毫秒级事务）**：
   接收到用户输入后，快速计算 canonical request hash，开启短事务持久化 `ServiceDeskRequest` 与 `WorkflowExecution`（初始状态为 `PROCESSING` / `QUEUED`）。提交并释放数据库连接。
2. **Agent Graph 执行阶段（无数据库事务）**：
   在事务外部调用 LangGraph。模型理解、意图分析、白名单路由、工具状态查询均在内存和应用层完成。如果图执行中断，数据库中保留最初的 `PROCESSING` 状态。
3. **Completion 阶段（短事务原子提交）**：
   Agent 计算出结果后，开启独立的简短事务：
   - 检验 Workflow 的当前版本（CAS 防并发覆盖）；
   - 如果需要建单，写入 `Ticket`；
   - 扭转 Workflow 终态（`SUCCEEDED` / `FAILED` 等）；
   - 写入 `ServiceDeskRequest` 的 `outcome`、`result_text` 与 `completed_at`。
   若此时发生异常，整体事务回滚，前端通过 GET 依然只能查到 `PROCESSING`，等待重试或人工对账，绝不出现残缺状态。

---

## 二、真实环境安全与并发测试工程学

### 1. 为什么在 CI/CD 中必须区分“离线验证”与“在线实测”？
很多初级开发者在写简历或项目总结时，习惯把“生成了 SQL”或“在 SQLite 上跑通了单元测试”夸大为“通过了 PostgreSQL 集成测试”。
在严谨的工程实践中：
- SQLite 不支持很多 PostgreSQL 特性（如真实的复合外键级联检查、行级锁行为、SAVEPOINT 的严苛语法限制、`CREATE EXTENSION` 等）。
- 因此，OpsPilot 设立了明确的代码防线：普通单元测试只在内存库上验证业务分支；PostgreSQL 专用并发测试（`test_postgres_integration.py`）必须由独立的测试数据库环境变量（`OPSPILOT_TEST_POSTGRES_URL`）显式激活。

### 2. 线程同步与竞争构造（`threading.Barrier`）
在并发测试中，为了确保多个线程**严格在同一时刻**命中数据库竞争条件，测试套件使用了 Python 的 `threading.Barrier(2)`：
```python
barrier = Barrier(2)

def worker():
    barrier.wait()  # 所有工作线程就绪后同时冲向数据库
    return service.accept_request(...)
```
这避免了由于线程启动先后顺序导致原本应该发生冲突的请求被顺序串行执行的假阳性（False Positive）。

---

## 三、面试问答精要（Q&A 锦囊）

### Q1：你们的 AI Agent 系统在高并发下，如何保证同一个用户重复点击或网络重试不会重复调用大模型？
> **回答要点**：
> “我们采用了‘两阶段事务持久化’与‘数据库唯一键幂等’的结合方案。前端请求必须携带 `Idempotency-Key`。在服务端，我们首先计算包含规范化文本与身份参数的 SHA-256 Request Hash。在 Intake 阶段，系统开启一个毫秒级的短事务，尝试在数据库中插入一条处于 `PROCESSING` 状态的工作流记录。该表建有 `(tenant_id, idempotency_key)` 的数据库唯一约束。
> 如果并发请求到来，第二个请求会在数据库层触发唯一冲突，我们在 SAVEPOINT 保护下捕获该冲突并比对 Request Hash。如果是相同内容的重试，直接返回已受理的接收回执，根本不会进入大模型调用流程；如果是相同 Key 但内容被篡改，则直接抛出 409 Conflict。这样既彻底避免了重复调用昂贵的大模型，又不会持有长事务阻碍数据库连接池。”

### Q2：为什么你们不用 Redis 分布式锁，而是用数据库的乐观锁（CAS）来管理工作流状态？
> **回答要点**：
> “在我们的业务场景中，工作流状态机是核心资产，数据的最终事实源必须是关系型数据库。引入 Redis 分布式锁固然可以做互斥，但会引入双写一致性问题——比如 Redis 锁成功但数据库写入因网络抖动超时，或者 Redis Key 过早超时导致并发锁失效。
> 我们的方案是在数据库 `workflow_executions` 表中维护一个自增的 `version` 字段。每次状态流转（例如从 `QUEUED` 到 `RUNNING`）都通过原子 SQL `UPDATE ... WHERE id = :id AND version = :expected_version` 完成。利用 PostgreSQL 行级排他锁的天然特性，多个并发修改同一工作流状态的请求中，严格只有一个能命中并使影响行数返回 1，其余请求影响行数均为 0 并返回失败。这种设计架构极简、零外部组件依赖，且具备 ACID 级别的确定性。”

### Q3：你们系统的多租户数据隔离是怎么实现的？如果程序员写漏了 WHERE tenant_id 怎么办？
> **回答要点**：
> “我们在架构上贯彻‘纵深防御’原则，将多租户隔离做到了数据库内核层。除了应用层每个 Repository 强制要求 `tenant_id` 入参外，我们在数据库模式设计中全面推行了**复合租户外键（Composite Tenant Foreign Key）**。
> 例如，工单表关联用户表不是单纯靠 `requester_id`，而是靠 `(requester_id, tenant_id) REFERENCES users(id, tenant_id)`。由于我们在父表上建立了 `(id, tenant_id)` 的复合唯一约束，即使应用层代码因为 Bug 或疏忽把租户 A 的工单赋给了租户 B 的用户 ID，PostgreSQL 在写入阶段会直接因外键二元组无法匹配而抛出 IntegrityError，直接在数据库底层杜绝了跨租户越权的可能。”
