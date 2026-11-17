# Agent评测与可观测性

## 数据集与执行
版本化JSONL，每例含case_id、角色/部门、输入上下文、授权文档ID、期望意图/类别、必需引用、允许工具、审批预期、最终结果规则。至少覆盖正常问答、无答案、错引、越权、注入、工具参数错误/失败、重复提交、中断、拒绝、恢复、幻觉、复杂转人工。每次运行记录代码commit、prompt/model/provider、检索配置、数据集hash和时间。人工标注做真值；LLM Judge仅辅助。

## 指标
| 指标 | 公式/来源 | 方法 |
|---|---|---|
| Intent accuracy | 正确意图数/总例数；标注集 | 离线分类 |
| Ticket classification accuracy | 类别与优先级规则匹配数/工单例数 | 离线+API集成 |
| Recall@K | 命中相关文档数/相关文档总数，按例后平均 | 4种检索策略消融 |
| MRR | 平均1/首个相关结果排名 | 检索标注集 |
| Answer faithfulness | 有证据支持的原子主张/可核查主张 | 人工抽样+规则引用检查 |
| Relevance | 满足问题关键点的标注比例 | 人工rubric，不以LLM独断 |
| Citation accuracy | 正确且支持主张的引用数/引用总数 | 文档片段人工标注 |
| Tool call success | 成功且符合schema/授权的调用数/调用总数 | 工具集成日志 |
| Task completion | 满足case终态条件数/总case | 离线端到端 |
| Approval correctness | 高风险正确暂停且低风险未误阻断的例数/相关例数 | 策略测试集 |
| Unauthorized access rate | 未授权数据泄漏case数/越权case数；目标必须为0 | 对抗安全集 |
| Recovery success | 故障注入后达到预期终态数/恢复case数 | 重启/重复执行测试 |
| P50/P95 latency | run端到端时长分位数 | OTel span时间戳 |
| Token/cost per task | provider usage token；费用=输入/输出token×配置单价 | 模型响应usage；缺失标unknown |

离线：固定集、无线上流量；集成：数据库/模型mock/工具协议；E2E：真实API、登录到审批恢复闭环。Baseline只记录首次实跑结果，不在设计文档填数值。回归按commit和数据hash比较，质量门禁以安全零泄漏、规则用例通过为硬门槛。

## Observability
每请求trace_id/run_id/ticket_id；span覆盖API、workflow节点、检索、模型、工具、审批、DB写入。记录开始/结束、状态、重试、错误码、模型名、token usage、检索document/version IDs和得分；敏感正文默认不采集，调试样本经脱敏与显式配置。指标含队列长度、耗时、错误率、重试数、pending approval和工具未知状态。Bad Case由用户反馈/规则失败/人工标注生成脱敏样本，经审核入版本数据集。Trace查询需资源授权。
