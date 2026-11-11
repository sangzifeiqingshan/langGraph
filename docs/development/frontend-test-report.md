# 前端改造测试报告（frontend-test-report.md）

## 一、后端回归

| 项 | 结果 |
| --- | --- |
| `pytest tests -q`（venv Py3.12，SQLite） | **165 项 passed / 0 failed**（exit=0，含新增 7 项接口测试） |
| PostgreSQL 16 双后端 | 此前已验证；本轮改动均为只读接口，回归通过 |
| `ruff check src tests` | All checks passed |

## 二、前端 UI 联调（Playwright + Chromium，真实服务）

| 页面 | 断言 | 状态 |
| --- | --- | --- |
| 登录页 | 渲染 + 表单交互 | ✅ |
| 工作台 | 4 统计卡 + 最近列表 | ✅ |
| 订单管理 | 列表 + 筛选 | ✅ |
| 售后管理 | 列表 + 状态筛选 | ✅ |
| 审批中心 | 待办列表 | ✅ |
| 知识库 | 文档列表 + 检索 | ✅ |
| 数据分析 | 折线/柱状/环形渲染 | ✅ |
| 系统管理 | 用户表（audit:read） | ✅ |
| 智能客服 | SSE 流式回复含 delivered | ✅ |
| JS 运行时错误 | **0** | ✅ |
| 404 资源 | **0** | ✅ |
| 截图 | 9 张（docs/development/redesign-*.png） | ✅ |

## 三、修复的缺陷（本轮联调发现）

| # | 缺陷 | 修复 |
| --- | --- | --- |
| D-34 | supervisor 对话查询顾客订单被拒（_answer 硬编码 user_id） | 补 order:read:any 权限分支 |
| — | api.js chatStream 引用未定义 authHeaders | 内联 Authorization 头 |
| — | F5 刷新被踢回登录页 | token 有效时异步恢复会话 |
| — | app.js 残留旧导入（pages/orders.js 等 6 个 404） | 导入路径修正 |

## 四、PWA 与移动端适配

| 项 | 状态 |
| --- | --- |
| manifest.webmanifest（名称/主题色/图标/standalone） | ✅ |
| Service Worker（静态 stale-while-revalidate，API 走网络） | ✅ |
| 响应式断点（1100px 卡片降列 / 900px 侧栏抽屉化 / 720px 单列） | ✅ |
| 手机实测 | **NOT_EXECUTED**（无真机，需用户手机访问局域网地址验证） |

## 五、未完成 / NOT_VERIFIED

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 知识库文档上传 | NOT_VERIFIED | 后端无上传接口（设计 P1），页面只做列表+检索 |
| 深色模式逐页截图核对 | NOT_EXECUTED | 切换机制已实现，需人工核对对比度 |
| PWA 安装到主屏幕 | NOT_EXECUTED | 需真机/HTTPS 环境（localhost 亦可安装，未实测） |
| 工作台"今日咨询量"趋势图 | 部分实现 | stats/analytics 已有按天聚合，前端工作台用统计卡呈现，图表在数据分析页 |
