# Agent 工作流设计

## 责任边界
采用单主Agent工作流，不引入多Agent。主流程负责状态编排；LLM仅做意图/字段候选、受证据约束的自然语言生成和可选分类建议。确定性代码负责认证、ACL、优先级/SLA规则、状态迁移、工具白名单、审批门禁、幂等、数据库写入和结果验证。模型输出经Pydantic schema校验，失败可一次修复/重试，之后澄清或转人工。

## 节点图
```mermaid
flowchart LR
 V[输入校验]-->I[意图/实体提取]
 I-->R[权限过滤检索]
 R-->Q[证据充分性规则]
 Q--不足-->C[澄清/转人工]
 Q--充足-->P[规划与业务规则]
 P-->G{动作风险}
 G--只读-->T[受控工具调用]
 G--高风险-->A[持久化审批中断]
 A-->|批准后恢复|T
 A-->|拒绝/超时|F[安全结束/升级]
 T-->X[结果验证与工单事务]
 X-->O[引用回答/审计/Trace]
```

## 工具契约
| 工具 | 输入/输出 | 权限 | 超时/重试 | 幂等与错误 |
|---|---|---|---|---|
| search_knowledge | query, filters → chunks+引用 | 后端按主体算ACL | 5s；只读可有限重试 | 无副作用；AUTH/INDEX/TIMEOUT |
| get_ticket | ticket_id → ticket | owner/队列策略 | 3s；2次退避 | 只读；NOT_FOUND/FORBIDDEN |
| create_ticket | typed ticket fields → ticket id | 用户可创建；字段由规则校验 | 5s；不盲重放 | 必须Idempotency-Key；CONFLICT/VALIDATION |
| update_ticket | id, version, transition → ticket | assigned agent/管理员 | 5s；乐观锁冲突不重试 | transition+version；INVALID_STATE/CONFLICT |
| get_approval / submit_approval | approval id, decision, comment → status | 指定审批人 | 3s；冲突后读状态 | approval一次决策；EXPIRED/ALREADY_DECIDED |
| get_task_status | run_id → state | run参与者/管理员 | 3s；安全重试 | 只读；NOT_FOUND |

所有工具使用JSON Schema、服务端身份上下文、RBAC与资源级授权；模型不能传入主体身份或任意SQL/URL。不可重试业务拒绝；网络结果不明时先按幂等键查询。

## 可靠策略
最大节点步数固定（建议12，架构配置）；不允许模型循环选工具。单次模型失败降级为澄清/人工。外部工具超时进入UNKNOWN并查幂等记录，避免盲目重复。Prompt injection只作为被引用的不可信内容，工具权限由代码决定。审批期间保存run_id、checkpoint、待执行命令摘要、策略版本；批准后重新校验授权、资源版本和风险策略再执行。
