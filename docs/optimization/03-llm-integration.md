# 优化轮报告 03：LLM 集成 + 04：RAG 实现（合并报告）

## 03：LLM 集成

### 已实现

| 项 | 内容 |
| --- | --- |
| 统一抽象 | `infra/llm.py`：OpenAI 兼容 chat/completions（httpx 直调，无 SDK 依赖）；配置驱动（SVC_LLM_BASE_URL/API_KEY/MODEL_ROUTER） |
| 结构化意图识别 | classify_intent：JSON 输出 + 枚举校验（8 类意图）+ 置信度；非 JSON/越权意图/超时 → 安全降级 None |
| **图路由接线** | intent_router：规则命中直接路由（不调 LLM，省钱且确定）；规则未命中 + LLM 置信度 ≥0.75 → 采信 LLM 意图映射路由；失败/低置信 → fallback（chat 层还有规则二级兜底） |
| 安全红线 | LLM 只产出意图分类，金额/审批/状态机全部由后端业务层决定（红线未动） |
| 超时/重试 | 8s 超时；异常全捕获降级，绝不阻断主流程 |

### 测试（8 项，全部 MockTransport）

无 key 降级 / 结构化解析 / 非.json 降级 / 越权意图枚举拒绝 / 超时降级 / 规则优先不调 LLM / 高置信路由 / 低置信 fallback。

### 联调状态

**真实 LLM 供应商联调：NOT_EXECUTED（无外部 API key）**。接口为 OpenAI 兼容，配置 `SVC_LLM_BASE_URL` + `SVC_LLM_API_KEY` 即可接入任何供应商（含本地 vLLM/Ollama）。

## 04：RAG 基础设施

### 已实现

| 项 | 内容 |
| --- | --- |
| HybridRetriever | `infra/retriever.py`：关键词召回（现有 LIKE）+ 向量召回（sqlite-vec 0.1.9 vec0 虚拟表）+ **RRF 融合（k=60）** |
| EmbeddingProvider | OpenAI 兼容 /embeddings，可插拔；**未配置 key 时向量路径自动跳过并如实标注 degraded=["vector_unavailable"]** |
| 索引接口 | index_chunks（文档入库时向量化写入 kb_vec） |
| 统一输出 | [{doc_no, title, snippet, score, sources}]，sources 标注召回路径 |

### 测试（3 项）

关键词命中种子文档 / 无 embedding 时如实降级 / 无命中如实返回空 + degraded。

### 联调状态

**真实 embedding 联调：NOT_EXECUTED（无外部 key）**；sqlite-vec 本地向量写入/检索已实现但同样依赖 embedding 模型产向量。

### 未完成（RAG 后续增强，NOT_STARTED）

- PDF/DOCX 解析与父子分块（当前知识来源为 seed 文本）
- 交叉编码器精排
- 金标测试集与 Recall@K/MRR 指标（需要真实 embedding 先跑通）
- 拒答阈值调优

### 诚实评估

RAG 当前为**基础设施就绪**状态：检索管道（混合召回+融合+降级标注）可用且可测，
但端到端"向量问答"需要真实 embedding 服务。接一个 OpenAI 兼容供应商后，
剩余工作仅是配置环境变量 + index_chunks 对现有 KB 文档建索引。
