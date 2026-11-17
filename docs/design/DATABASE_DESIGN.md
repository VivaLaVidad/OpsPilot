# 数据库设计（PostgreSQL）

UUID主键；所有业务表含created_at/updated_at UTC。MVP单组织但核心业务行含tenant_id，预留隔离而不做计费多租户。敏感正文控制访问，审计追加写。

| 表 | 关键字段/关系 | 索引/约束 |
|---|---|---|
| departments | id, tenant_id, name, parent_id | unique(tenant_id,name) |
| users | id, tenant_id, department_id, email, display_name, status, token_version | unique(tenant_id,email); department索引 |
| roles / permissions / user_roles / role_permissions | RBAC关联表 | 关联唯一约束 |
| knowledge_documents | id, tenant_id, owner_department_id, title, source_name, status, active_version, classification, deleted_at | tenant/status/dept索引 |
| knowledge_chunks | id, document_id, version, ordinal, content, metadata, embedding vector, content_hash | unique(document_id,version,ordinal); HNSW按规模启用 |
| tickets | id, tenant_id, requester_id, department_id, assignee_id, category, priority, status, sla_due_at, version, idempotency_key | unique(tenant_id,idempotency_key); status/assignee队列索引 |
| ticket_messages | id, ticket_id, author_id, kind, body, redacted_body | ticket+created索引 |
| ticket_assignments | id, ticket_id, from_user_id, to_user_id, reason, created_at | ticket索引 |
| workflow_executions | id, ticket_id nullable, requester_id, graph_thread_id, state, current_node, attempt, lease_until, version, error_code | state/lease索引 |
| workflow_checkpoints | id, execution_id, checkpoint_key, payload(jsonb), created_at | unique(execution_id,checkpoint_key)；敏感信息不得入payload |
| approval_requests | id, execution_id, ticket_id, approver_id, status, action_summary, decision_comment, decided_at, version, expires_at | status/approver索引；execution唯一待决约束由事务控制 |
| tool_executions | id, execution_id, tool_name, idempotency_key, request_hash, status, result(jsonb), error_code, started_at, finished_at | unique(tool_name,idempotency_key); status索引 |
| audit_logs | id, tenant_id, actor_id, action, resource_type, resource_id, request_id, before/after摘要, created_at | resource与created索引；应用禁止update/delete |
| evaluation_datasets | id, name, version, manifest_hash, created_at | unique(name,version) |
| evaluation_results | id, dataset_id, case_id, run_id, metric_values(jsonb), model_config, created_at | dataset/case索引 |

事务：工单状态迁移+评论/审计同事务；审批决策+outbox同事务；工具账本用独立事务先claim再完成；外部副作用不包在数据库长事务中。工单、用户、文档采用软删除/停用；审计按保留策略归档。workflow checkpoint加密/限制大小，避免持久化完整敏感prompt。删除用户通过匿名化外键策略保留审计主体快照。
