# API设计

前缀`/api/v1`；JSON；时间RFC3339 UTC。当前已实现的服务台端点仍处于 development/test actor resolver 边界，没有正式 JWT/RBAC。其他表格条目是后续 API 设计，不代表已有实现。服务台 POST 使用 `Idempotency-Key`，返回明确 outcome；处理中和未知工具结果使用 HTTP 202。跨租户/非请求人读取均安全返回 404。

## 已实现：服务台纵向切片（Milestone 2D.1.4）

`POST /service-desk/requests` 请求体仅为 `{"message":"..."}`，Pydantic v2 `extra="forbid"` 且长度为 1–4000。客户端不能传 tenant、requester、department、workflow、ticket 或工具参数。响应字段为 `request_id`、`workflow_execution_id`、`outcome`、`response`、`ticket_id`、`workflow_status`、`completed_at`。

Outcome 包含 `ANSWERED`、`NEEDS_CLARIFICATION`、`TICKET_CREATED`、`PROCESSING`、`NEEDS_RECONCILIATION`、`FAILED`。重复 POST 返回持久化结果或 HTTP 202 状态；不会第二次执行 Agent。`GET /service-desk/requests/{request_id}` 只在可信租户/当前请求人范围读取。未知 `STARTED` 工具账本映射 `NEEDS_RECONCILIATION`，不自动重跑。

错误复用稳定处理器：未找到/不可见为 404；幂等冲突和 CAS 冲突为 409；请求 schema 错误为 422；未预期异常不返回 SQL、凭证或堆栈。当前 tenant/actor 来自 `DEVELOPMENT_TENANT_ID` 和 `DEVELOPMENT_ACTOR_ID`；生产认证尚未实现。

| 方法/URL | 请求→响应 | 权限/错误/幂等 |
|---|---|---|
| POST `/auth/login` | email/password→token,user | 匿名；401/429；不幂等 |
| GET `/users/me` | →身份/角色/部门 | authenticated; 401 |
| GET `/departments` | cursor→items | admin/部门管理；403 |
| POST `/knowledge/documents` | multipart file,metadata→document | knowledge_admin；413/415/422；hash去重 |
| GET `/knowledge/documents` | status,cursor→items | ACL过滤；403 |
| POST `/knowledge/search` | `{query,top_k}`→chunks,citations | authenticated；部门过滤强制；422/503 |
| POST `/tickets` | category,summary,description,priority?→ticket | employee；规则覆盖priority；幂等键必需；409/422 |
| GET `/tickets` | status,assignee,cursor→items | owner/队列ACL；403 |
| GET `/tickets/{id}` | →ticket,messages,history | 404/403 |
| POST `/tickets/{id}/assignments` | assignee_id,reason→assignment | IT/管理员；version；409 |
| PATCH `/tickets/{id}/status` | status,comment→ticket | IT/规则校验；If-Match；422/409 |
| POST `/conversations/{id}/messages` | message→run_id,state | employee；幂等键；202 |
| GET `/runs/{id}` | →state,node,events | owner/IT；404/403 |
| GET `/runs/{id}/events` | SSE事件流 | 同run读取权限；断线可重连Last-Event-ID |
| GET `/approvals` | status,cursor→items | approver/admin |
| POST `/approvals/{id}/decision` | decision,comment,version→status | 指派审批人；409重复决策；幂等键 |
| POST `/runs/{id}/resume` | reason→run state | 系统/授权IT；仅等待状态；幂等键 |
| GET `/runs/{id}/trace` | →spans摘要 | owner/IT，敏感字段脱敏 |
| POST `/evaluations` | dataset_id,config→job_id | admin/evaluator；202；幂等键 |
| GET `/evaluations/{id}` | →status,metrics,bad_cases | evaluator/admin |

错误码：401未认证、403无权、404资源不存在/不可见、409状态或版本冲突、422输入/规则失败、429限流、503依赖不可用、500内部错误。错误不返回stack trace、prompt密钥或其他部门资源存在性细节。
