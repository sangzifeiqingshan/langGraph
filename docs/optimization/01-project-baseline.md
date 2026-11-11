# 优化轮报告 01：项目基线（2026-11-11 19:30）

## 基线状态

| 项 | 值 |
| --- | --- |
| Git | 已初始化（本轮新增），基线提交 `229bbf3`（MVP 全量：165 测试绿 + 前端产品化 + PWA） |
| 工作区 | 基线提交后 clean，优化成果按阶段提交 |
| 测试基线 | 165 项 passed / 0 failed（SQLite；PG 16 此前已验证） |
| Lint | ruff All checks passed |
| 依赖 | langgraph 1.2.20 / checkpoint 4.3.1 / sqlite saver 3.1.3 / sqlalchemy 2.0 async / fastapi 0.162 |
| 迁移 | Alembic head（26 表） |
| 数据库 | SQLite（dev/test）+ PostgreSQL 16（compose，实测） |

## 待核查清单核查结论（任务书第二节逐项）

| 清单项 | 核查结论 |
| --- | --- |
| LangGraph PG Checkpointer 依赖兼容 | **存在 → 已解决**（-postgres 3.2.0，见 02 报告） |
| 真实 LLM 未完整接入 | **存在 → 部分解决**（抽象层+结构化意图+降级测试；真实供应商联调 NOT_EXECUTED） |
| 知识库 LIKE 检索升级 RAG | **存在 → 未实施**（本轮未动，见 09 最终报告排期） |
| 支付网关 Mock | **存在（设计如此）** → 抽象已具备（PaymentGateway 接口 + query_refund 可对账），真实沙箱 NOT_EXECUTED |
| Refresh Token 兑换接口 | **存在 → 已补齐**（POST /auth/refresh + 轮换，见 06 报告） |
| 退款对账与异常恢复加强 | **部分存在 → 已补**（后台对账任务：unknown → 网关查询收敛；人工入口 retry-execute 已有） |
| 定时任务体系 | **存在 → 已补轻量方案**（进程内 asyncio 周期任务：对账 60s + 幂等清理 3600s；SVC_BG_TASKS=0 可禁用） |
| 多租户 | 存在 → 按任务书第十阶段评估，本轮 NOT_STARTED（单企业定位） |
| 生产监控/备份/DR | 部分 → 备份脚本本轮补（见 08 报告） |
| 压测 P99 分析 | 部分本轮未重做（NOT_EXECUTED） |

## 项目结构盘点（3.1）

全部模块齐备：api/v1（9 路由模块）+ schemas + models（26 表）+ domain（aftersales/refund/approval/idempotency）+ rules + graph（nodes/subgraphs/checkpoint）+ mcp_client + mcp_servers×3 + infra（db/logging/metrics/seed/security/tasks/llm）+ tests（6 目录）+ frontend（ESM SPA + PWA）+ compose + CI。

## 备份方案（3.2 无 Git 处理要求）

Git 仓库已建立并提交基线——所有优化工作可回滚（`git revert/reset` 到 229bbf3）。
