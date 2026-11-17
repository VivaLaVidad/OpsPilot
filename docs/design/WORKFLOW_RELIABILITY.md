# 工作流可靠性设计

LangGraph仅编排；PostgreSQL是业务事实源与checkpoint持久层。工作流执行和工单是不同状态机，通过run_id关联；工单状态由领域服务事务更新，checkpoint不得取代业务记录。

## 状态
Run：QUEUED→RUNNING→WAITING_APPROVAL/WAITING_USER→SUCCEEDED/FAILED/CANCELLED；失败可RETRYABLE。Approval：PENDING→APPROVED/REJECTED/EXPIRED。Ticket：OPEN→TRIAGED→IN_PROGRESS→PENDING_APPROVAL→RESOLVED→CLOSED，另有ESCALATED；迁移由规则表校验。

## 崩溃矩阵
| 事故 | 处理 |
|---|---|
| 工单已创建、响应前崩溃 | 同一幂等键唯一约束返回原ticket；恢复时先读工具执行账本，不再创建 |
| 审批通过、尚未执行 | 审批事务写decision和outbox事件；恢复扫描已批准未执行的run，重新授权后执行 |
| 工具成功、checkpoint未更新 | tool_executions先以唯一idempotency_key记STARTED；结果成功写SUCCEEDED；重放先读账本返回已有结果 |
| 用户重复提交 | API幂等键与请求hash唯一；相同hash返回原run，不同payload冲突 |
| 双管理员审批 | approval行`SELECT FOR UPDATE`或version CAS；仅PENDING可决策，第二个收到409 |
| 重启未完成任务 | 启动扫描RUNNING/WAITING状态；租约过期的运行由worker claim；恢复checkpoint并核对外部执行账本 |

工具副作用不能与本地事务做分布式原子提交；采用outbox、幂等执行器、UNKNOWN状态查询和人工补偿。指数退避仅用于明确可重试的网络/限流错误，设最大次数与总时限；永久错误进失败队列，由人工重放。并发run对同一工单使用version乐观锁。审计记录追加写、应用层禁止更新删除，并与业务事务同提交；强不可篡改需外部WORM/签名存储，MVP不宣称防DB管理员篡改。
