import sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import pathlib
p = pathlib.Path("D:/software/langGraph/docs/development/frontend-redesign.md")
p.write_text("""# 前端产品化改造说明（2026-11-11）

## 一、改造概述

将开发调试型单文件页面改造为**企业级 SaaS 运营控制台**（浅色为主 + 深色模式切换）。

技术形态：**多文件无构建 SPA**（浏览器原生 ESM，hash 路由），保留原静态服务/部署方式不变（compose nginx 或 FastAPI SPA 挂载），零新增前端构建依赖。

## 二、文件结构

```
frontend/
├── index.html               # 壳（/app/ 入口，加载 SW 与 ESM）
├── manifest.webmanifest     # PWA 清单（名称/主题色/图标/standalone）
├── sw.js                    # Service Worker（静态 stale-while-revalidate，API 走网络）
├── icons/icon.svg           # 应用图标
└── assets/
    ├── styles.css           # 设计 tokens（浅/深主题）+ 组件样式
    ├── api.js               # 统一请求封装（认证/错误信封/401 处理/SSE 流封装）
    ├── ui.js                # 组件库（DataTable/StatusTag/Modal/Drawer/EmptyState/StatCard…）
    ├── charts.js            # 手写 SVG 图表（折线/柱状/环形，无外部依赖）
    ├── app.js               # 路由 + AppLayout（Sidebar/Topbar）+ 登录页 + 会话恢复
    └── pages/
        ├── dashboard.js     # 工作台（真实统计 + 最近订单/售后/会话）
        ├── chat.js          # 智能客服（会话列表 + SSE 流式 + 路由回放）
        ├── business.js      # 订单管理 / 售后管理（列表+筛选+详情抽屉）
        └── misc.js          # 审批中心 / 知识库 / 数据分析 / 系统管理
```

## 三、页面清单（8 页，全部真实 API）

| 页面 | 数据来源 | 说明 |
| --- | --- | --- |
| 登录页 | POST /auth/login + /auth/me | Enter 提交、加载态、错误展示、品牌感 |
| 工作台 | GET /stats/dashboard | 4 统计卡 + 最近订单/售后/会话 |
| 智能客服 | GET /chat/conversations、POST /chat/stream | 会话列表、SSE 流式、路由回放、降级标注 |
| 订单管理 | GET /orders、GET /orders/{no} | 分页列表 + 状态筛选 + 详情抽屉（商品明细） |
| 售后管理 | GET /aftersales、GET /aftersales/{no} | 状态筛选 + 详情抽屉（状态流转表） |
| 审批中心 | GET /approvals、POST /approvals/{id}/decide | 待办列表 + 二次确认 + 执行结果回显 |
| 知识库 | GET /kb/documents、POST /kb/search | 文档列表 + 检索测试（无命中如实标注） |
| 数据分析 | GET /stats/analytics | 折线趋势 + 工具柱状 + 退款环形（真实聚合） |
| 系统管理 | GET /admin/users、/admin/audit、/admin/rules | 按权限展示（audit:read / rule:manage） |

菜单按 `me.permissions` 动态显示（如无 approval:decide:tier1 则隐藏审批中心）。

## 四、新增后端接口（兼容性只读接口）

| 接口 | 用途 | 文件 |
| --- | --- | --- |
| GET /api/v1/stats/dashboard | 工作台统计卡 | api/v1/stats.py |
| GET /api/v1/stats/analytics?days=7 | 数据分析趋势/Agent/工具统计 | 同上 |
| GET /api/v1/orders（列表） | 订单分页（customer 仅本人） | api/v1/extensions.py |
| GET /api/v1/chat/conversations | 会话列表（含消息数） | 同上 |
| GET /api/v1/kb/documents | KB 文档列表 | 同上 |
| GET /api/v1/admin/users | 用户列表（audit:read） | 同上 |

既有接口契约未做任何破坏性修改。

## 五、已知问题修复（改造中发现并修复）

1. **刷新掉登录**（F5 后 sessionStorage 清空被踢回登录页）→ token 有效时异步拉 /auth/me 恢复会话。
2. **supervisor 无法通过对话查询顾客订单**（_answer 硬编码 user_id 过滤）→ 补 order:read:any 权限分支（D-34）。
3. **api.js chatStream 引用未定义的 authHeaders** → 内联 Authorization 头。
4. PWA：manifest + sw（静态 stale-while-revalidate，API 走网络）。
