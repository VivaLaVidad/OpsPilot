# OpsPilot 2C.2 工程知识记录

本文只记录当前实现和验证边界；不把待做能力写成既成事实。

## SQLAlchemy Session 生命周期

- `backend/app/db/session.py` 的 `get_db_session()` 为每个请求提供同步 `Session`，并在依赖退出时关闭。
- `backend/app/services/tool_execution.py` 的 `ToolExecutionService` 要求 Session 没有已开启事务，并以 `with session.begin()` 作为单次业务操作的事务边界。
- `backend/app/core/database_errors.py` 只把驱动确认连接失效或 SQLSTATE class 08 的数据库异常分类为依赖不可用；`backend/app/api/v1/health.py` 和通用异常处理使用相同规则。
- `backend/tests/test_business_models.py::test_service_rejects_session_with_existing_transaction` 验证事务边界；`test_service_transaction_rolls_back_after_commit_failure` 验证提交阶段异常回滚。
- 本阶段没有切换为 `AsyncSession`，也没有把事务放进 Repository。

## Service 与 Repository 分层

- `backend/app/repositories/workflow_execution.py` 只负责 tenant-scoped WorkflowExecution 查询。
- `backend/app/repositories/tool_execution.py` 负责 tenant-scoped ToolExecution 查询、创建/读取竞争结果和带租户条件的结果更新。
- `backend/app/services/tool_execution.py` 负责验证父执行、规范化请求、事务、幂等语义、状态转换和 ORM 到不可变 Receipt 的转换。
- Repository 不创建或关闭 Session，不 commit/rollback。没有通用 BaseRepository。
- 对应测试：`test_workflow_repository_scopes_get_and_lock_to_tenant`、`test_tool_repository_scopes_read_and_update_to_tenant`。

## 多租户数据边界

- `backend/app/security/tenant.py` 的不可变 `TenantContext` 与 `resolve_development_tenant()` 只支持 development/test 中由服务端显式配置的单组织 tenant。
- `backend/app/api/dependencies/tenant.py` 不读取请求 body、header 或 query。生产认证尚未实现；不得把 development resolver 称作认证或完整多租户安全。
- ToolExecution 查询/更新条件包含 tenant_id；父执行先由 `WorkflowExecutionRepository` 以 tenant_id 过滤，数据库复合外键再次约束父子租户一致。
- 对应测试：`backend/tests/test_tenant_context.py` 和 `backend/tests/test_business_models.py` 中的跨租户父记录、查询与结果更新用例。
- `backend/tests/test_health_api.py::test_non_connection_database_error_is_not_misreported_as_503` 验证普通 SQLAlchemyError 不会被伪装成数据库断连；`test_database_error_returns_503_without_leaking_and_closes_session` 覆盖确认的连接失效。
- 其他业务模型的完整租户外键和 RBAC 授权仍未完成。

## Canonical JSON 与 SHA-256

- `canonical_request_hash()` 位于 `backend/app/services/tool_execution.py`。输入包括 execution_id、tool_name、规范化参数和 operation_version；JSON 键排序、固定分隔符、UTF-8，拒绝非有限浮点数和不支持类型，再计算 SHA-256。
- Hash 不包括时间戳、随机值或 HTTP 传输字段。相同 key 的另一个 execution_id 会产生不同 hash。
- 对应测试：`test_canonical_request_hash_is_stable_for_mapping_order`、`test_canonical_request_hash_distinguishes_semantic_inputs`、`test_canonical_request_hash_rejects_non_json_values`。
- Hash 本身不是加密，不应被当作敏感字段保护机制。

## 幂等与 PostgreSQL 唯一约束竞争

- 数据库约束为 `uq_tool_executions_tenant_tool_idempotency`，作用域是 tenant + tool + key。
- Repository 在事务中用 savepoint 执行 INSERT/flush；只有识别到目标唯一约束冲突时才读取既有记录，其他完整性错误继续抛出。Service 比较 request_hash：相同则复用 receipt，不同则 `IdempotencyConflict`。
- `backend/tests/test_business_models.py` 覆盖 SQLite 顺序行为；`backend/tests/test_tool_execution_postgres.py` 中两个并发用例要求显式配置本地 `_test` PostgreSQL 数据库且已有 0002 schema。
- 本次未配置 PostgreSQL 测试 URL，因此 PostgreSQL 并发行为没有执行或验证。SQLite 结果不能代替该证据。

## 状态机与并发更新

- 当前状态定义在 `backend/app/db/models/enums.py`：STARTED、SUCCEEDED、FAILED、UNKNOWN。
- Service 只允许 STARTED 到三种终态；相同终态与相同结果可幂等返回，不同终态或结果变化抛 `InvalidToolExecutionTransition`。更新 SQL 同时限制 id、tenant、tool、key 和 STARTED 状态；Repository 在支持的数据库上读取时请求行锁。
- 对应测试：`test_service_records_allowed_terminal_outcome`、`test_service_repeated_identical_terminal_outcome_is_idempotent`、`test_service_rejects_transition_between_terminal_states`、`test_service_rejects_changed_payload_for_same_terminal_status`。
- SQLite 不提供 PostgreSQL `FOR UPDATE` 的并发语义；该部分仍需 PostgreSQL 测试。

## 外部副作用与数据库事务边界

- 本阶段只建立 ledger 和结果记录 Service；没有外部工具执行器。
- 数据库事务不覆盖未来的网络工具调用。本地 STARTED 记录不能单独证明副作用未发生或 exactly-once；UNKNOWN 不自动恢复，FAILED 不自动重试。
- 下阶段需为工具执行器设计下游幂等键传播、超时后状态核实及人工补偿，再用故障注入测试验证。
