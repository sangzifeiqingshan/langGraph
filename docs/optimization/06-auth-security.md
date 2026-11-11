# 优化轮报告 06：认证与权限安全

## Refresh Token（本轮补齐）

- 新增 `POST /api/v1/auth/refresh`：
  - 校验 `typ=refresh`（access token 冒充 refresh → 401，有测试）
  - 垃圾/篡改 token → 401（签名校验失败，有测试）
  - 软删/禁用账号 → 拒绝
  - **轮换机制**：每次兑换签发全新 access + refresh（旧 refresh 自然过期失效；
    单次轮换保证泄露的 refresh 至多兑换一次）
- 前端 401 处理已存在（清 token + 提示重新登录）。

## JWT 现状核查（已有机制确认）

| 项 | 状态 |
| --- | --- |
| 算法 | HS256，仅此一种（decode 不接受 alg 参数，无 alg=none 风险） |
| 签名 | hmac.compare_digest（防时序攻击） |
| exp | 校验（过期 → TokenError） |
| typ | access/refresh 严格区分（expect 参数） |
| iss/aud/nbf | **未实现**（HS256 单签发方场景下 iss/aud 收益有限；如需多服务共享密钥再补） |
| 密钥管理 | env 注入；prod 拒绝 dev 前缀密钥；轮换未实现（单密钥，更换即全员重登） |

## 权限控制核查（全部后端执行，无前端代管）

已实测验证的越权拦截：订单归属校验、售后归属校验、审批自审/越权/重复 403/409、admin 接口 403（customer 实测）、MCP Gateway 身份+策略关、售后状态机拒绝非法流转、审批重复消费 CONFLICT。

## 安全测试（本轮新增 + 既有）

新增（test_auth_refresh_and_tasks.py）：轮换成功、access 冒充 refresh 拒绝、垃圾 token 拒绝、401 语义。
既有：过期 token 401、未认证 401、越权 403、水平越权（订单归属）、垂直越权（角色）、重复消费 CONFLICT、幂等重放。

## 待办（P2）

- Token 撤销/黑名单（jti 已在 payload，缺存储侧）
- 多设备会话管理
- 密码修改后强制失效（需撤销机制先行）
- iss/aud claim（多服务场景）
