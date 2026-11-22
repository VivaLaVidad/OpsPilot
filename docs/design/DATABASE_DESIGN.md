# 数据库设计（PostgreSQL）

UUID主键；所有业务表含created_at/updated_at UTC。MVP单组织但核心业务行含tenant_id，预留隔离而不做计费多租户。敏感正文控制访问，审计追加写。

| 表 | 关键字段/关系 | 索引/约束 |
|---|---|---|
| departments | id, tenant_id, name, parent_id | unique(tenant_id,name); unique(id,tenant_id) |
| users | id, tenant_id, department_id, email, display_name, status, token_version | unique(tenant_id,email); department索引 |
| roles / permissions / user_roles / role_permissions | RBAC关联表 | 关联唯一约束 |
| knowledge_documents | id, tenant_id, owner_department_id, title, source_name, status, active_version, classification, deleted_at | tenant/status/dept索引 |
| knowledge_chunks | id, tenant_id, document_id, version, ordinal, content, metadata, embedding vector, content_hash | unique(document_id,version,ordinal); HNSW按规模启用 |
| tickets | id, tenant_id, requester_id, department_id, assignee_id, category, priority, status, sla_due_at, version, idempotency_key, request_hash | unique(tenant_id,idempotency_key); unique(id,tenant_id); requester/department composite FK enforce tenant match |
| ticket_messages | id, tenant_id, ticket_id, author_id, kind, body, redacted_body | ticket+created索引 |
| ticket_assignments | id, tenant_id, ticket_id, from_user_id, to_user_id, reason, created_at | ticket索引 |
| workflow_executions | id, tenant_id, ticket_id nullable, requester_id, graph_thread_id, state, current_node, attempt, lease_until, version, error_code, idempotency_key, request_hash | unique(tenant_id,idempotency_key); unique(id,tenant_id); composite FK(ticket_id,tenant_id) → tickets(id,tenant_id); state/lease索引 |
| workflow_checkpoints | id, execution_id, checkpoint_key, payload(jsonb), created_at | unique(execution_id,checkpoint_key)；敏感信息不得入payload |
| service_desk_requests | id, tenant_id, requester_id, submitted_text, request_hash, workflow_execution_id, outcome, result_text, ticket_id, completed_at, created_at/updated_at | requester/workflow/ticket 使用 tenant 复合外键；unique(tenant_id,workflow_execution_id)；文本长度 1–4000；结果状态与完成时间检查约束 |
| approval_requests | id, tenant_id, execution_id, ticket_id, approver_id, status, action_summary, decision_comment, decided_at, version, expires_at | status/approver索引；execution唯一待决约束由事务控制 |
| tool_executions | id, tenant_id, execution_id, tool_name, idempotency_key, request_hash, status, result(jsonb), error_code, started_at, finished_at | unique(tenant_id,tool_name,idempotency_key); composite FK (execution_id,tenant_id) → workflow_executions(id,tenant_id); status索引 |
| audit_logs | id, tenant_id, actor_id, action, resource_type, resource_id, request_id, before/after摘要, created_at | resource与created索引；应用禁止update/delete |
| evaluation_datasets | id, name, version, manifest_hash, created_at | unique(name,version) |
| evaluation_results | id, dataset_id, case_id, run_id, metric_values(jsonb), model_config, created_at | dataset/case索引 |

工具执行幂等范围是 tenant + tool + idempotency key。Service 计算规范化请求的 SHA-256：相同 key/hash 返回已有记录；相同 key、不同 hash 返回冲突。租户身份由可信服务端上下文提供，不从请求体读取。Repository 负责带 tenant 条件的读写但不提交；Service 控制事务。该规则只保证本地执行账本的幂等记录，不保证外部工具副作用 exactly-once。

ServiceDeskRequest 使用 NFC + 去除首尾空白后的正文计算 SHA-256（包含 requester 与 schema 版本）；数据库保留首次提交的原始正文。Intake Service 在一个数据库事务中创建/获取 WorkflowExecution 并写入 ServiceDeskRequest；相同租户、幂等键和请求指纹重放时返回原记录，不覆盖首次正文，内容不同则冲突。LLM 或外部调用不得放在该事务内。当前仅由 SQLite 行为测试和 Alembic offline SQL 检查提供证据，PostgreSQL 迁移尚未实连验证。

Milestone 2D.1.4 在 0004 为 ServiceDeskRequest 增加安全业务 outcome、面向用户的 result_text、ticket_id 和 completed_at；PROCESSING/NEEDS_RECONCILIATION 不设置完成时间。迁移对旧请求不伪造最终答复，而将其标成 NEEDS_RECONCILIATION。Ticket、WorkflowExecution 和 ServiceDeskRequest 的工单关联使用 `(ticket_id, tenant_id)` 复合外键，Ticket requester/department 也以复合外键限制租户一致性。IT Support department UUID 来自服务端 Settings，创建时校验部门属于当前租户，不允许客户端或模型指定。

HTTP 首次 intake 以短事务保存请求和 PROCESSING 结果；LLM/图运行在该事务之外。图在 HTTP 调用中延迟工作流终态迁移；Completion Service 在短事务中按 WorkflowExecution version/state CAS，幂等创建 Ticket（唯一键 tenant + idempotency key），关联 Ticket、迁移状态并覆盖请求结果。数据库唯一键处理并发 Ticket 插入；SQLite 不能证明 PostgreSQL 并发冲突时的隔离/等待行为。STARTED 工具账本只表现为 NEEDS_RECONCILIATION，不自动执行第二次。

事务：工单状态迁移+评论/审计同事务；审批决策+outbox同事务；工具账本用独立事务先记录 STARTED，再另一个事务记录结果；外部副作用不包在数据库长事务中。工单、用户、文档采用软删除/停用；审计按保留策略归档。workflow checkpoint加密/限制大小，避免持久化完整敏感prompt。删除用户通过匿名化外键策略保留审计主体快照。
