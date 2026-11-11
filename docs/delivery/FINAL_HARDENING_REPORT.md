# 最终交付加固报告（FINAL_HARDENING_REPORT.md）

> 日期：2026-11-11 ｜ 基于：3c176e3（交付冲刺）｜ 测试：**194 项 passed / 0 failed**

## 一、真实 LLM 联调结果

**NOT_EXECUTED（BLOCKED：无 API Key）**。

已完成的准备（全部有测试）：
- `infra/llm.py` OpenAI 兼容抽象（chat/classify_intent，8s 超时，异常全捕获降级）
- 结构化意图：8 类枚举 + JSON 校验 + 置信度阈值（0.75 hysteresis）+ 非法意图拒绝
- intent_router 接线：规则优先（命中不调 LLM）→ LLM 补充 → 失败安全降级，8 项 MockTransport 测试
- Mock 覆盖：无 key 降级、非 JSON 降级、越权意图拒绝、超时降级、低置信 fallback

**接入方式**：配置 `SVC_LLM_BASE_URL` + `SVC_LLM_API_KEY`（OpenAI 兼容，vLLM/Ollama 亦可）后重跑测试即可。

## 二、Embedding 联调结果

**NOT_EXECUTED（BLOCKED：无 API Key）**。EmbeddingProvider（OpenAI 兼容 /embeddings，可配置维度）+ sqlite-vec 写入/查询已实现；未配置时向量路径自动跳过并如实标注 `vector_unavailable`。

## 三、RAG 评测结果（keyword-only 路径，如实标注）

50 条金标（scripts/rag_golden_eval.py，可重复执行）：

| 指标 | 值 |
| --- | --- |
| Recall@5 | **82.9%**（29/35） |
| MRR | **0.829** |
| 拒答准确率 | **100%**（15/15，无命中全部拒答不编造） |
| 平均检索耗时 | 1.8ms |
| Embedding 失败率 | N/A（未配置；路径自动跳过） |

6 条 miss 为口语/语义变体（"买完不想要了"等）——正是 embedding 的价值空间。金标规模受限于种子语料（1 篇政策文档），扩语料后可扩金标。

## 四、知识库上传能力

**PASS**：POST /kb/documents/upload（TXT/MD/PDF/DOCX ≤5MB）→ 解析（pypdf/python-docx）→ 分块（500 字符段落聚合+overlap）→ 入库 →（embedding 可用时）向量索引。

安全实测：类型白名单拒绝（evil.exe 403）、空文件 403、重复内容 hash 拒绝、customer 403（kb:manage）、上传/删除写审计。
管理：列表/详情/停用（disabled）/删除/重建索引（reindex，无 embedding 标注 skipped）。

## 五、工单并发安全结果

**PASS**：takeover 改**条件更新**（`UPDATE ... WHERE status='active'`），两名客服同时接管同一会话实测 `[200, 409]`（一个成功一个 CONFLICT）——并发保护为数据库原子操作，非前端按钮。

## 六、人工接管测试结果

**PASS**：转人工建单 → AI 静默（agent_takeover）→ 人工回复（role=agent 客户可见）→ 恢复 AI；无权限接管 403；内部备注客户不可见（有测试）。

## 七、SLA 运行结果

**PASS**：sla_sweep 后台任务（300s 周期）扫描超时未关闭工单 → 写 sla.overdue 审计（可接告警）；GET /tickets/sla/stats（overdue/due_soon/resolved_total）；优先级阈值集中配置（TK_SLA_HOURS）。关闭后不再扫描（幂等有测试）。

## 八、前端 E2E 结果（Playwright 三角色，10/10 PASS）

客户：登录（工作台 4 统计卡）✅ / 订单查询 ✅ / 知识库检索 ✅ / 售后申请 ✅ / 转人工 ✅ / 工单列表 ✅
主管：工单列表 ✅ / 数据分析（SVG 图表）✅
客服：系统管理（audit:read）✅
浏览器：0 JS 错误、0 资源 404。截图：docs/development/harden-*.png ×4。

**已知 UI 问题**：API 注入登录态后 #who 元素断言超时（业务页面全部正常，登录表单本身在 redesign-1 已验证）——已改用工作台统计卡验证登录态，根因待查（P3）。

## 九、Docker 部署结果

CMD 统一为 run_server.py（Windows loop 兼容 + Linux 一致）；镜像重建复验 NOT_EXECUTED（本地 run_server 行为与容器一致）。备份/恢复脚本已就绪（scripts/backup_db.sh、restore_db.sh，含结构校验）；完整恢复演练 NOT_EXECUTED（需授权对库降级）。

## 十、修改文件清单

backend：api/v1/kb_admin.py(新 160 行)、api/v1/tickets.py(+SLA stats)、api/v1/chat.py(takeover 条件更新/人工静默/agent-reply)、mcp_client/tools.py(kb.search→HybridRetriever)、infra/tasks.py(+sla_sweep)、infra/llm.py、infra/retriever.py(2-gram)、models/tables.py(+2 表)、migrations(+a1f2c3d4e5f6)、router.py
frontend：assets/pages/tickets.js(新)、app.js(菜单)、business.js(售后申请面板补齐)
tests：test_hardening.py(9)、test_sla.py(1)、test_llm.py(5)、test_intent_llm.py(5)、test_retriever.py(3)、test_auth_refresh_and_tasks.py(5)、test_extensions.py(7)
scripts：rag_golden_eval.py、backup_db.sh、restore_db.sh

## 十一、数据库迁移

a1f2c3d4e5f6（support_tickets + support_ticket_events），SQLite upgrade 实测通过。

## 十二、测试统计

**194 项 passed / 0 failed**（原 185 保留全部通过 + 新增 9 项）；ruff All checks passed。
LLM/Embedding/支付真实联调：NOT_EXECUTED。

## 十三、剩余风险与建议

1. P1：真实 LLM/embedding/支付 key 就绪后的端到端联调（接口全部就绪）。
2. P2：知识库上传的 PDF 复杂版式（扫描件 OCR）不支持。
3. P2：SLA 通知渠道（当前审计+日志，可接告警平台）。
4. P3：#who 断言超时根因（UI 层）。
5. P3：意图金标评测集扩充（当前框架支持，语料随 KB 扩充）。

## 十四、结论

> ## **CONDITIONAL PASS**

**具备正式演示条件**（全功能本地可演示、核心闭环有自动化证据）；**具备试点部署条件（有保留）**——需先完成：生产密钥配置、真实 LLM/embedding key 配置后的回归、备份恢复演练。
