# 优化轮报告 07：可观测性与后台任务

## 后台任务体系（本轮新增，轻量方案）

**取舍**：不引入 Celery/Redis——当前任务量为单实例低频（对账几十条、清理小时级），
进程内 asyncio 周期任务即可满足；避免过度复杂的任务架构（任务书要求）。

`infra/tasks.py`（lifespan 启动，SVC_BG_TASKS=0 可禁用）：

| 任务 | 周期 | 行为 |
| --- | --- | --- |
| refund_reconcile | 60s | 查 status=unknown 的退款流水（≤50 条/轮），调网关 query_refund（以 DB 为事实源）收敛 success；FAILED 保持 unknown 下一轮再查（禁止未知状态重复执行资金操作）；人工入口为已有 retry-execute |
| idempotency_cleanup | 3600s | 清理 72h 前的幂等键（防表膨胀；语义由业务表承载） |

特性：幂等收敛型任务（多 worker 重复执行无副作用）、异常全捕获（失败记日志下一轮继续）、
可禁用开关、进程内常驻（worker 重启由 lifespan 重新拉起，无状态丢失——任务的输入是 DB 状态本身）。

## 监控指标现状

已有：/metrics Prometheus（graph_runs/tool_calls+latency/refund_total）、agent_runs+tool_calls 落库、
trace_id ContextVar 全链路结构化日志、readyz 组件探测。
本轮新增任务日志（对账收敛笔数）。

待补（P2）：SSE 断连率、LLM token 用量（依赖真实 LLM 接入）、DB 连接池指标暴露。

## 日志脱敏核查

结构化日志仅记录 id/编号/状态/延迟；密码/token/API key 无落盘点（security 层不打印；错误信封只含 code+message+trace_id）。
