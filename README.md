# Enterprise SmartService

企业级智能客服与售后工单处理系统（FastAPI + LangGraph + SQLAlchemy async + MCP）。

设计基线：`docs/design/`（v1.1，合并版 `Enterprise-SmartService-Design.md`，基线 `merge-20261110`）。
过程文档：`docs/development/`（现状分析、任务清单、测试报告、部署手册、交付报告）。

## 技术栈

| 层 | 技术 |
| --- | --- |
| 后端 | FastAPI + Pydantic v2 + SQLAlchemy 2.0 async |
| 数据库 | PostgreSQL 16（测试可用 SQLite）+ Alembic 迁移 |
| 编排 | LangGraph 1.x（interrupt/resume + Checkpointer） |
| 工具 | 3 个 MCP Server（order / aftersales / kb，共 11 个工具） |
| 前端 | 单文件静态页（nginx 反代，无构建步骤） |
| 部署 | Docker Compose（7 个服务） |

## 目录结构

```
backend/
  src/smartsvc/
    main.py            # FastAPI 入口
    config.py          # 配置（SVC_ 前缀环境变量）
    constants.py       # 状态枚举 / 权限码 / 阈值默认值
    api/v1/            # REST 接口（auth/orders/aftersales/approvals/chat/kb/admin/agent）
    api/errors.py      # 统一错误信封
    domain/            # 业务服务（aftersales/refund/approval/idempotency）
    rules/             # 规则引擎（售后资格 / 风险 / 审批路由）
    graph/             # LangGraph 图（state/routing/nodes/subgraphs/checkpoint）
    mcp_client/        # 工具策略表 + Gateway + 11 个工具实现
    mcp_servers/       # MCP 协议层（3 个 Server，stdio/streamable-http）
    infra/             # DB 会话 / 安全(JWT) / 种子数据 / Alembic 迁移
  tests/               # unit(102) / integration(25) / concurrency(4) / load
frontend/
  index.html           # 单页（登录/订单/售后/审批/SSE 对话）
  nginx.conf           # 反代配置
docker-compose.yml     # 7 服务：backend/frontend/postgres/redis/3×MCP
```

## 本地启动

### 方式一：本地 Python（推荐，一键脚本）

```bat
:: 项目根目录下双击或执行
start.bat
```

脚本会自动完成：venv 准备 → 依赖安装 → 迁移 → 启动单进程服务（API + 前端静态页同源）。

- 前端页面：**http://localhost:8100/app/**
- API 文档：http://localhost:8100/docs   指标：/metrics
- 停止：关闭弹出的服务窗口

> 端口说明：本机 8000/8080 常被其他服务（如 portainer）占用，脚本固定用 **8100**。
> 原理：`SVC_FRONTEND_DIR` 指向前端目录时由 API 进程托管静态页（同源免 CORS）。

### 手动方式（等价于脚本内部步骤）

```bash
cd backend
python -m pip install -e ".[dev]"
python -m alembic upgrade head          # 建表（26 张）
SVC_ENV=dev SVC_FRONTEND_DIR=../frontend uvicorn smartsvc.main:app --port 8100
# dev 环境启动时会自动灌演示数据；/app/ 即前端
```

### 方式二：Docker Compose（一键全栈）

```bash
cp backend/.env.example backend/.env
docker compose up --build -d
# 前端 http://localhost:18080   后端 http://localhost:18000
# 启动时自动执行迁移 + 灌演示数据
```

### 演示账号

| 账号 | 角色 | 密码 |
| --- | --- | --- |
| 13800000001 | customer（顾客） | Passw0rd! |
| 13800000002 | supervisor（审批 tier1） | Passw0rd! |
| 13800000003 | finance（审批 tier2） | Passw0rd! |
| 13800000004 | admin | Passw0rd! |

## 环境变量

全部以 `SVC_` 为前缀，完整清单见 [`backend/.env.example`](backend/.env.example)。常用项：

| 变量 | 说明 | 默认 |
| --- | --- | --- |
| `SVC_ENV` | dev / test / staging / **prod** | dev |
| `SVC_DATABASE_DSN` | 数据库连接串（asyncpg/aiosqlite） | SQLite 文件 |
| `SVC_JWT_SECRET` | JWT 签名密钥 | ⚠️ prod 下必须修改，否则拒绝启动 |
| `SVC_CHECKPOINT_DSN` | LangGraph Checkpointer（空=内存，支持 sqlite/postgres） | 空 |
| `SVC_LLM_API_KEY` | LLM 密钥（空则对话走模板降级） | 空 |
| `SVC_MCP_TRANSPORT` | MCP 传输：stdio / streamable-http | stdio |
| `SVC_TEST_DSN` | 测试目标库（压测/PG 回归用） | 空（用 SQLite） |

## 测试

```bash
cd backend
python -m pytest tests -q                       # 全量（126 项，SQLite）
SVC_TEST_DSN="postgresql+asyncpg://app_rw:app_rw@127.0.0.1:55432/smartsvc" \
  python -m pytest tests -q                     # PostgreSQL 16 回归

# 压测（需先 compose up）
python tests/load/loadtest.py --workers 200 --rounds 3
```

浏览器端到端：`frontend/e2e_browser.py`（Playwright + Chromium）。

## MCP Server

三个独立进程（`backend/src/mcp_servers/`），默认 stdio，可切 streamable-http：

```bash
python -m mcp_servers.order_mcp        # 4 个只读工具，端口 8001
python -m mcp_servers.aftersales_mcp   # 1 读 4 写，端口 8002
python -m mcp_servers.kb_mcp           # 2 个只读工具，端口 8003
```

## 文档

| 文档 | 内容 |
| --- | --- |
| `docs/design/` | 设计文档 v1.1（需求/架构/工作流/数据库/规范） |
| `docs/development/00-项目现状与差距分析.md` | 当前完成度与差距 |
| `docs/development/01-完整开发任务清单.md` | 38 项任务及状态 |
| `docs/development/04-测试报告.md` | 测试结果与缺陷记录 |
| `docs/development/07-最终交付报告.md` | 最终交付结论 |
