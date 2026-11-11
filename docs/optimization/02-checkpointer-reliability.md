# 优化轮报告 02：LangGraph Checkpointer 可靠性

## 结论：**互斥已解除，PG Checkpointer 生产可用**

## 发现

| 项 | 改造前 | 改造后 |
| --- | --- | --- |
| langgraph-checkpoint | 4.3.1 | 4.3.1（不变） |
| langgraph-checkpoint-postgres | 2.0.25（要求 checkpoint<3 → 与 4.3.1 互斥） | **3.2.0**（兼容 checkpoint 4.x） |
| langgraph-checkpoint-sqlite | 3.1.3（要求 >=4.3.1） | 3.1.3（不变） |
| 组合状态 | 互斥 → PG saver 装不上 → memory 降级 | **三者共存，实测兼容** |

根因：此前只装到 -postgres 2.0.x（老线）。3.x 线（3.2.0）已同步 checkpoint 4.x。

## 实施内容

1. **pyproject**：extras `pg` 更新为 `langgraph-checkpoint-postgres>=3.0,<4.0`；requirements.lock 重新生成（含 3.2.0）。
2. **PG saver 真实性验证**（smartsvc-pg 容器实例）：
   - `setup()` 建表幂等 ✓
   - `aput/aget/alist` 读写 ✓
   - **跨连接读取**（模拟另一 worker）✓
3. **checkpoint.py 改造**：
   - 生产环境（env=prod）下 Checkpointer 初始化失败（依赖缺失/连接失败）**直接抛 RuntimeError 禁止启动**——落实"禁止生产静默降级为 MemorySaver"。
   - 非 prod 降级保留但记录 ERROR 日志（本地开发可继续）。
   - `memory_fallback_postgres` 语义保留（测试可断言降级路径）。
4. **Windows psycopg 兼容**：ProactorEventLoop 不支持 psycopg async →
   - `main.py` 进程启动最早期设置 `WindowsSelectorEventLoopPolicy`；
   - 新增 `run_server.py` 统一启动入口（win32 用 uvicorn `loop="none"` 使 policy 生效——uvicorn CLI 的 loop=auto 在 win32 强制 Proactor，绕不过 policy）；
   - start.bat 与 Dockerfile CMD 均切换到 run_server.py。

## 端到端恢复验证（任务书 4.2 核心场景）

```
顾客申请 860 元退款（PG checkpoint，interrupt）
  → checkpointer=postgres（日志确认）
  → 服务进程强制终止（模拟崩溃）
  → 重启服务（同 PG DSN）
  → 主管审批 decide
  → resumed=True（从 PG checkpoint 恢复执行）
  → execution.status=success，退款流水 RF202611111146429A3FB7
  → 重复 decide → CONFLICT（防重复消费）
  → 售后单最终 refunded
RECOVERY OK: restart -> resume -> refund exactly once
```

**未发生重复退款**：resume 后执行退款时被幂等键短路保护（execute_refund 阶段 0 校验），checkpoint 与业务库状态一致性由既有事务边界保证。

## 已知限制

- Windows 本地跑 PG Checkpointer 需要 SelectorEventLoop（run_server.py 已处理）；Linux 容器默认即 selector。
- 多 worker 恢复（--workers 2 下同时 resume 同一 thread）由 thread_lock（PG advisory lock）互斥，已有测试覆盖单进程语义；跨进程 advisory 语义待多容器压测时复验（NOT_VERIFIED）。
