# 前端 API 集成清单（frontend-api-integration.md）

所有页面均使用真实后端接口，无静态假数据。统一经 `assets/api.js` 封装（Bearer 认证、错误信封解析、401 统一处理）。

## 已联调接口

| 接口 | 方法 | 页面 | 联调状态 |
| --- | --- | --- | --- |
| /auth/login | POST | 登录页 | ✅ VERIFIED（Playwright 实测） |
| /auth/me | GET | 全局状态条 | ✅ VERIFIED |
| /stats/dashboard | GET | 工作台 | ✅ VERIFIED（4 统计卡渲染） |
| /stats/analytics?days=7 | GET | 数据分析 | ✅ VERIFIED（趋势折线/柱状/环形渲染） |
| /orders?status=&limit= | GET | 订单管理 | ✅ VERIFIED（分页列表） |
| /orders/{order_no} | GET | 订单详情抽屉 | ✅ VERIFIED |
| /aftersales?status= | GET | 售后管理 | ✅ VERIFIED |
| /aftersales/{request_no} | GET | 售后详情抽屉（含状态流转） | ✅ VERIFIED |
| /approvals?status=pending | GET | 审批中心 | ✅ VERIFIED |
| /approvals/{id}/decide | POST | 审批决策 | ✅ VERIFIED（二次确认+结果回显） |
| /kb/documents | GET | 知识库 | ✅ VERIFIED |
| /kb/search | POST | 知识库检索测试 | ✅ VERIFIED（含无命中如实标注） |
| /chat/conversations | GET | 智能客服会话列表 | ✅ VERIFIED |
| /chat/conversations/{id}/messages | GET | 会话历史 | ✅ VERIFIED |
| /chat/stream (SSE) | POST | 智能客服 | ✅ VERIFIED（delivered 断言通过） |
| /admin/users | GET | 系统管理 | ✅ VERIFIED（403 权限隔离实测） |
| /admin/audit?limit=&offset= | GET | 系统管理 | ✅ VERIFIED |
| /admin/rules | GET | 系统管理 | ✅ VERIFIED |
| /healthz | GET | 服务状态灯 | ✅ VERIFIED |

## 本轮新增的后端接口

见 `frontend-redesign.md` 第四节（stats.py + extensions.py，全部只读聚合）。

## 前后端一致性修复

| 问题 | 修复 |
| --- | --- |
| supervisor 对话查询顾客订单被拒（_answer 硬编码 user_id） | 补 order:read:any 权限分支（D-34） |
| api.js chatStream 引用未定义 authHeaders（模块级 ReferenceError） | 内联 Authorization 头 |
| F5 刷新后 sessionStorage 清空被踢回登录 | token 有效时异步 /auth/me 恢复会话 |
