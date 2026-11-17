# API设计

前缀`/api/v1`；JSON；时间RFC3339 UTC。统一响应成功`{"data":...,"meta":...}`，错误采用`{"error":{"code":"...","message":"...","request_id":"...","details":{}}}`。列表游标分页`limit`默认20最大100、`cursor`；写请求使用`Idempotency-Key`，乐观锁用`If-Match`/version。Bearer JWT；资源级授权每次由后端执行。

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
