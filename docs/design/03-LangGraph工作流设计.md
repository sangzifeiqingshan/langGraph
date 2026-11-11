# 03 LangGraph 工作流设计

| 项 | 内容 |
| --- | --- |
| 文档版本 | v1.1 |
| 文档状态 | 设计基线（待评审） |
| 上游 | 01 项目需求分析、02 系统总体架构 |
| 下游 | 04 数据库设计、05 技术选型与开发规范 |
| 重要性 | **本项目核心设计文档**。若本文的 HITL 与幂等设计不成立，整个项目不成立 |

> 命名基线：`supervisor`、`order_subgraph`、`kb_subgraph`、`aftersales_subgraph`、`review_subgraph`、`response`、`memory_write`、`fallback`。跨文档必须一致。

---

## 1. 设计目标与本文要回答的问题

### 1.1 目标

| 目标 | 可验证结果 |
| --- | --- |
| 图编排真实落地 | 至少 3 处条件路由、2 处并行、1 处循环保护、1 处真实 interrupt |
| 决策确定性 | 金额与资格不经过 LLM |
| 中断可恢复 | 杀进程后 resume 成功，且不重复退款 |
| 状态可控 | 单 run 业务步骤 ≤ 30（`MAX_STEPS`），上下文 ≤ 6000 token |
| 可追踪 | 每个节点执行有记录，可还原链路 |

### 1.2 必须回答的 9 个问题（来自任务要求）

| # | 问题 | 答案位置 |
| --- | --- | --- |
| 1 | 为什么需要 Supervisor？ | §4.1 |
| 2 | 为什么用 LangGraph 而不是链式调用？ | §2.3 |
| 3 | 哪些场景需要并行？ | §10 |
| 4 | 哪些节点需要条件路由？ | §8 |
| 5 | 如何避免 Agent 职责重复？ | §3.3 |
| 6 | 如何控制循环与最大执行次数？ | §14 |
| 7 | 如何处理状态污染与上下文过长？ | §15 |
| 8 | 如何处理中断后的状态恢复？ | §12 |
| 9 | 如何避免重复执行退款等有副作用的工具？ | §13 |

---

## 2. Agent 整体设计

### 2.1 核心主张：不是所有东西都该做成 Agent

任务书列出了 8 个"Agent"。经评估，**只有 3 处真正需要 LLM 参与决策**，其余应降级为"LLM 节点"或"确定性节点"。这不是偷懒，而是把不可控面压到最小。

### 2.2 组件形态判定表

| 候选组件 | 任务书设想 | 实际形态 | 判定理由 |
| --- | --- | --- | --- |
| Supervisor | Agent | **Subgraph（1 LLM 节点 + 确定性路由）** | 调度需要"分类"，但"分类后去哪"是固定映射表，不需要 LLM 自由决定 |
| Intent Agent | Agent | **LLM Node（结构化输出）** | 单次调用即可，无工具循环，做成 Agent 是浪费 |
| Order Agent | Agent | **Subgraph（3 节点，含 1 次槽位补全 LLM）** | 流程固定：定位订单→查→格式化。LLM 只在"用户说得模糊"时补槽位 |
| Knowledge Agent | Agent | **Subgraph（5 节点，RAG 流水线）** | 检索是确定性流水线；LLM 只在 query 改写与答案生成处出现 |
| AfterSales Agent | Agent | **Subgraph（6 节点）** | 业务主线必须确定：采集→校验→路由→审批→执行 |
| Decision Agent | Agent | **取消，改为 RuleEngine 节点** | 决策必须确定性（BR-BND） |
| Review Agent | Agent | **Subgraph（1 确定性 + 1 LLM）** | 政策/引用校验是代码；只有"表述一致性"需要 LLM |
| Response Agent | Agent | **Node（流式生成）** | 单次生成，无循环 |

**形态定义**：

| 形态 | 定义 | 是否调用 LLM | 是否可循环 |
| --- | --- | --- | --- |
| LLM Agent | 自主决定调用哪个工具、可多轮 ReAct | ✅ | ✅ |
| LLM Node | 固定输入固定输出，单次调用（可结构化输出） | ✅ | ❌ |
| 确定性 Node | 纯 Python 逻辑 / 服务调用 | ❌ | ❌ |
| Subgraph | 多个 Node 组成的可复用子图，有独立 State | 视内部节点 | 内部可控 |

**结论**：本项目 **0 个真正的 ReAct Agent**。所有 LLM 调用都是"单次、有结构、可校验"的。这是刻意的架构选择：

> 一个会自己决定"要不要调退款接口"的 Agent，在生产环境是负债而不是资产。我们需要的不是自主性，而是**可预测的分支**。

### 2.3 为什么是 LangGraph 而不是链式调用

| 需求 | 链式（LCEL / 手写 pipeline） | 状态机（自研） | LangGraph |
| --- | --- | --- | --- |
| 条件分支 | 可以（RunnableBranch），但分支后难以回到主干 | 可以 | ✅ 原生 |
| 循环（追问、重试） | 困难，需要外层 while + 手工传状态 | 可以 | ✅ 原生 |
| **中断数小时后恢复** | ❌ 无法序列化整个链的中间态 | 需要自研持久化 | ✅ Checkpointer |
| 状态快照 / 时间旅行 | ❌ | 需自研 | ✅ |
| 并行 + 结果汇聚 | 有限 | 需自研 | ✅ Send + reducer |
| 子图复用 | ❌ | 需自研 | ✅ |
| 流式输出节点级事件 | 需自研 | 需自研 | ✅ `stream_mode=updates` |

**决定性理由**：本项目存在"人工审批可能等 2 小时"的场景。朴素实现是在数据库里存一个 `pending` 状态，然后写一堆"恢复时怎么回到断点"的代码——这正是 Checkpointer 要解决的问题。**用 LangGraph 的唯一硬理由是可恢复的中断**，其他理由都是次要的。

如果这个项目没有人工审批，用 LCEL + 几个函数就够了。这一点必须在评审时明确，避免"为了用 LangGraph 而用"。

### 2.4 主图结构

```mermaid
flowchart TD
    START([START]) --> SUP[supervisor<br/>调度子图]
    SUP --> ROUTE{route}
    ROUTE -->|knowledge| KB[kb_subgraph]
    ROUTE -->|order| ORD[order_subgraph]
    ROUTE -->|aftersales| AS[aftersales_subgraph]
    ROUTE -->|clarify| RESP[response]
    ROUTE -->|escalate| FB[fallback]
    KB --> REV[review_subgraph]
    ORD --> REV
    AS --> REV
    REV -->|pass| RESP
    REV -->|reject| RESP
    RESP --> MEM[memory_write]
    FB --> MEM
    MEM --> END([END])

    style SUP fill:#e3f2fd,stroke:#1565c0
    style AS fill:#fff3e0,stroke:#ef6c00
    style REV fill:#f3e5f5,stroke:#6a1b9a
```

主图只有 8 个节点，其中 3 个是子图。**刻意的扁平化**：主图不承载业务细节，任何一个业务子图内部改动都不会影响主图。

---

## 3. Agent 职责划分

### 3.1 职责矩阵

| 组件 | 输入 | 输出 | 允许调用的工具 | 允许写 State 的字段 |
| --- | --- | --- | --- | --- |
| `supervisor.bootstrap` | thread_id, user_id | history_digest, memory_facts, execution_identity 初始化 | — | 上下文、身份 |
| `supervisor.intent_router` | user_input, history_digest | intent, slots, missing_slots, route | —（不调工具） | 理解类 |
| `order_subgraph` | slots.order_no 或时间范围 | order_snapshot, shipment, order_ref | `order.*`（只读） | 业务快照、evidence |
| `kb_subgraph` | user_input, intent | evidence[], citations[] | `kb.*` | evidence、citations |
| `aftersales_subgraph` | slots, order_snapshot | request_no, decision, approval, executed_ops | `aftersales.*`（含写） | 售后类 |
| `review_subgraph` | draft_answer, evidence, order_snapshot | review_result, 可能改写 draft | — | 输出质量 |
| `response` | draft_answer / route | final_answer（流式） | — | 输出 |
| `memory_write` | 会话摘要 | — | — | 不写 State（写 Store） |
| `fallback` | errors[], reason | final_answer（转人工话术） | — | 输出 |

### 3.2 关键约束：State 写入分区

上表"允许写 State 的字段"是**强制契约**。实现方式：每个节点声明 `writes: tuple[str, ...]`，在节点包装器里校验，越权写入抛 `StateContractError`（仅开发/测试环境抛，生产记 error 日志并丢弃）。

这解决"状态污染"：`kb_subgraph` 不可能把 `order_snapshot` 改坏，`response` 不可能改 `decision`。

### 3.3 如何避免职责重复

| 重复风险 | 场景 | 规避手段 |
| --- | --- | --- |
| 订单数据被两处查 | 售后子图也需要订单 | **订单快照的唯一生成入口是售后子图的 `load_order_snapshot` 节点（节点 15）**，只读一次并写入 State，后续节点一律读 State；`order_subgraph` 只服务纯查询意图。`order_subgraph` 与 `aftersales_subgraph` 之间**不建边**（避免同 run 内两段业务），因此售后不依赖任何「前置跑过 order」的隐含契约 |
| 政策解释重复 | 售后拒绝时也要解释政策 | 售后子图返回 `reason_code`，由 `response` 统一渲染话术；不在售后子图里写政策文案 |
| 审核与生成都想"改答案" | review 发现问题 | review 只允许"追加约束"（`constraints[]`），由 `response` 重新生成，不允许 review 直接写 final_answer |
| 意图识别散落各处 | 子图内部又想判断意图 | 子图不重新识别意图；若发现 intent 明显错误，返回 `route_hint` 由 supervisor 重新决策 |
| 记忆读写两处 | bootstrap 与 memory_write | 只由这两个节点读写 Store，其余节点只读 State 中的 `memory_facts` |

### 3.4 为什么不做一个大 Agent 自由调用所有工具

| 方案 | 优点 | 缺点 |
| --- | --- | --- |
| 单 Agent + 10 个工具（ReAct） | 代码少 | 工具选择不确定；无审批中断点；无法保证"退款前必须过规则"；10 个工具的 schema 会让选错率显著上升 |
| **Supervisor + 专精子图** | 每个子图工具集小（≤5），选择确定；审批点位置固定；可单测 | 代码多，需要设计状态契约 |

**选择后者的核心理由**：审批必须插在"决策之后、执行之前"的**固定位置**。自由 ReAct 循环里，这个位置是不确定的——模型可能先调退款再问审批。**流程确定性优先于灵活性**。

---

## 4. Supervisor 调度机制

### 4.1 为什么需要 Supervisor

三个具体问题只能由 Supervisor 回答：

1. **跨子图的顺序问题**："用户要先查物流，再根据结果决定是否退款"——这需要决定先走 `order_subgraph` 再进 `aftersales_subgraph`，单个子图无法决定。
2. **意图歧义与澄清轮次控制**："那个东西什么时候到"——需要结合 history 判断指代，并决定是澄清还是直接查。
3. **统一的中止权**：步数超限、循环检测、全局降级，必须有一个集中的裁决点（对应 02 §11.4）。

### 4.2 Supervisor 的形态：规则优先 + LLM 兜底

```mermaid
flowchart TD
    A[bootstrap] --> B{槽位是否足够?}
    B -->|否, 且 clarify_count < 2| C[route=clarify]
    B -->|是或已澄清2轮| D{规则路由表命中?}
    D -->|命中, 置信度高| E[route=查表结果]
    D -->|未命中 / 多意图冲突| F[intent_router LLM]
    F --> G{confidence >= 0.6?}
    G -->|是| E
    G -->|否| H{clarify_count < 2?}
    H -->|是| C
    H -->|否| I[route=escalate]
    C --> J[写 State]
    E --> J
    I --> J
```

**规则路由表**（先于 LLM 执行，覆盖 80% 流量）：

| 前置信号 | 路由 | 置信 |
| --- | --- | --- |
| 消息含 11 位或 `ORD` 前缀订单号，且含"到哪/物流/发货/快递" | `order`（物流分支） | 高 |
| 含订单号 + "退/换/维修/退款/不要了" | `aftersales` | 高 |
| 含"怎么退/几天能退/保修多久/政策" 且不含具体订单号 | `knowledge` | 高 |
| 纯问候/感谢 | `response`（固定话术，不调 LLM） | 高 |
| 其他 | → LLM 分类 | — |

**设计取舍**：不采用"LLM 自主决定调用哪个子图"的经典 Supervisor。原因：
- 每次路由多一次 LLM 调用 → 首 token 延迟 +0.5~1s（违反 NFR-P-01）；
- 路由结果不可测试（同一个输入两次可能不同）；
- 规则能覆盖的信号（订单号、关键词）本来就该用规则。

LLM 只处理"规则表未命中"的模糊表达。**这使得路由在绝大多数情况下是确定且可回归的。**

### 4.3 Supervisor 的状态转移

| 当前 route_history 尾部 | 条件 | 动作 |
| --- | --- | --- |
| `order` | 查询成功且用户问的是物流异常 | 允许继续进 `aftersales`（同 run 内串联），并置 `route_history` 加标记 |
| `order` | 查询成功且仅咨询 | 直接 `review` |
| 同 route 连续 3 次 | — | 判定死循环 → `escalate` |
| step_count ≥ 12 | — | → `escalate` |

### 4.4 多意图的串行处理

用户一句话可能包含两个诉求："我的耳机还没到，帮我退了"。

| 方案 | 说明 | 结论 |
| --- | --- | --- |
| 并行两个子图 | 但退款依赖物流结果（未收到货 → 仅退款而非退货） | ✗ 有依赖 |
| LLM 拆分为多个 task 并顺序执行 | 增加复杂度 | 延后（P2） |
| **MVP：主意图优先 + 明确告知** | 识别主意图 = `aftersales`，子图内部会查物流，并在回复中同时回答物流问题 | ✅ 采用 |

MVP 的 `aftersales_subgraph` 在 `intake` 阶段会读 `shipment`，因此"未收到货"的判断天然被覆盖，不需要真的拆分双意图。这个取舍要在文档中说明，避免被当成缺陷。

---

## 5. Graph 与 Subgraph 设计

### 5.1 图清单

| 图 | 类型 | 节点数 | State | 用途 |
| --- | --- | --- | --- | --- |
| `main_graph` | 主图 | 8 | `ServiceState` | 顶层编排 |
| `supervisor` | 子图 | 3 | `ServiceState`（共享切片） | 上下文准备 + 路由 |
| `order_subgraph` | 子图 | 4 | `OrderState` | 订单/支付/物流查询 |
| `kb_subgraph` | 子图 | 5 | `KbState` | 检索问答 |
| `aftersales_subgraph` | 子图 | 8 | `AfterSalesState` | 售后全流程 |
| `review_subgraph` | 子图 | 3 | `ReviewState` | 输出审核 |

### 5.2 子图 State 隔离与合并

子图使用**独立 State 类型**，避免污染主 State：

```python
# app/graph/subgraphs/order/state.py
class OrderState(TypedDict):
    # 入参（由主图注入）
    user_id: str
    order_no: str | None
    phone_tail: str | None
    time_range_days: int
    intent_sub: Literal["detail", "payment", "shipment"]
    # 内部
    candidates: list[dict]
    order_snapshot: dict | None
    shipment: dict | None
    anomaly: dict | None
    errors: Annotated[list[dict], add]

# 编译后作为 main_graph 的节点
order_node = order_subgraph.compile()

# 但通过包装器做显式的入参映射与出参白名单
def order_node_wrapper(state: ServiceState) -> dict:
    sub_in = {
        "user_id": state["user_id"],
        "order_no": state.get("slots", {}).get("order_no"),
        "phone_tail": state.get("slots", {}).get("phone_tail"),
        "time_range_days": 30,
        "intent_sub": _sub_intent(state),
    }
    sub_out = order_subgraph.invoke(sub_in)
    return {                              # 出参白名单：只回传这 4 个字段
        "order_ref": sub_out.get("order_snapshot", {}).get("order_no"),
        "order_snapshot": sub_out.get("order_snapshot"),
        "snapshot_version": sub_out.get("order_snapshot", {}).get("version"),
        "shipment": sub_out.get("shipment"),
    }
```

**为什么不用共享 State 的 `input_schema`/`output_schema`**：LangGraph 支持给子图指定不同 schema，但一旦共享同一个 State 对象，子图内部仍然可能读到不属于它的字段（如 `decision`），进而产生隐式耦合。显式 wrapper 虽然多几行，但**契约看得见**，测试也容易（可以单独 `invoke(sub_in)` 测子图）。

### 5.3 order_subgraph

```mermaid
flowchart LR
    S([in]) --> A[locate_order]
    A --> B{找到唯一订单?}
    B -->|否, 有候选| C[need_disambiguation]
    B -->|否, 无结果| D[not_found]
    B -->|是| E{intent_sub}
    E -->|detail/payment| F[fetch_order_detail]
    E -->|shipment| G[fetch_shipment]
    G --> H[classify_anomaly]
    F --> O([out])
    G --> O
    H --> O
    C --> O
    D --> O
```

- `locate_order`：先用正则提取订单号；没有则按 `user_id + 时间范围` 查列表；列表 > 1 条 → 返回候选（不允许默认取最新）。
- `classify_anomaly`：**确定性规则**（超 72h 无更新 / 派送失败 ≥2 / 退回 / 丢件申报），映射到 `anomaly.type`，不由 LLM 判断。LLM 只在 `response` 里把类型翻译成人话。

### 5.4 kb_subgraph

```mermaid
flowchart LR
    S([in]) --> A[query_rewrite]
    A --> B[hybrid_retrieve<br/>向量 + BM25 → RRF]
    B --> C[rerank]
    C --> D[evidence_grade]
    D --> E{证据充分?}
    E -->|是| F[kb_answer]
    E -->|否| G[no_evidence]
    F --> O([out])
    G --> O
```

- `query_rewrite`：LLM，把口语转成检索式（"用了俩月坏了" → "保修期 质量问题 维修"）。输出必须是短句，限制 ≤ 30 字。
- `evidence_grade`：确定性判断（Top1 分数阈值 + 是否命中类目过滤 + 引用条数 ≥ 1）。不充分时**禁止生成结论**。
- `no_evidence`：返回 `route_hint=escalate`，让主图走 fallback。

### 5.5 aftersales_subgraph（核心）

```mermaid
flowchart TD
    S([in]) --> LSN[load_order_snapshot]
    LSN --> A[intake]
    A --> B{关键槽位齐备?}
    B -->|否| C[need_more_info]
    B -->|是| D[create_request]
    D --> E[rule_eval + risk_assess<br/>并行 Send]
    E --> F[compose_decision]
    F --> G{decision.result}
    G -->|reject| R[reject_path]
    G -->|auto_approve| K[revalidate_snapshot]
    G -->|need_approval| H[approval_gate<br/>interrupt]
    H --> I{审批结果}
    I -->|rejected| R
    I -->|approved| IC{订单在途未签收?}
    IC -->|否| K
    IC -->|是| LGI[intercept_logistics]
    LGI -->|accepted| K
    LGI -->|rejected/pending| R
    K --> L{快照一致?}
    L -->|否| E
    L -->|是| M[execute_operation<br/>幂等]
    M --> N[confirm_result]
    N --> T[ticket_sync]
    T --> O([out])
    R --> O
    C --> O

    style H fill:#fff3e0,stroke:#ef6c00,stroke-width:2px
    style M fill:#ffebee,stroke:#c62828
```

`revalidate_snapshot` 失败回到 `rule_eval` 是**唯一允许的环**，且有次数上限（见 §14）。

### 5.6 review_subgraph

```mermaid
flowchart LR
    S([in]) --> A[policy_check<br/>确定性]
    A --> B{命中禁语/超权限承诺?}
    B -->|是| C[add_constraint]
    B -->|否| D[consistency_check<br/>LLM]
    D --> E{与订单/规则数据矛盾?}
    E -->|是| C
    E -->|否| F[citation_check]
    C --> F
    F --> O([out])
```

- `policy_check`：正则/词表（"保证赔偿""一定到账""承诺 24 小时"等超权限表述）+ 数字校验（回答中的金额必须出现在 `decision.amount_breakdown` 中）。
- `consistency_check`：LLM，只判断"话术是否与结构化事实矛盾"，输出 `{consistent: bool, conflict_fields: []}`。**不允许它改答案**，只产出 `constraints`。
- `citation_check`：回答中出现政策结论时必须有 `citations`，否则降级为"请稍等，为您转人工"。

---

## 6. State 状态结构设计

### 6.1 完整定义

```python
# app/graph/state.py
from typing import Annotated, Any, Literal, NotRequired, TypedDict
from operator import add

Route = Literal["knowledge", "order", "aftersales", "clarify", "escalate"]

def merge_dict(left: dict, right: dict) -> dict:
    return {**left, **right}

class ServiceState(TypedDict):
    # ========== ① 标识（写入后不可变）==========
    thread_id: str                       # = conversation_id
    run_id: str
    conversation_id: str
    user_id: str
    user_role: Literal["customer", "agent", "supervisor", "finance", "admin"]
    execution_identity: Literal[         # 工具权限依据，仅系统节点可写
        "user_session", "agent_session", "system_approved"
    ]
    trace_id: str

    # ========== ② 输入 ==========
    user_input: str
    client_msg_id: str                   # 消息幂等
    attachments: NotRequired[list[dict]]

    # ========== ③ 理解 ==========
    intent: NotRequired[dict]            # {name, confidence, sub_intent}
    slots: NotRequired[dict[str, Any]]   # order_no/reason/atype/quantity/...
    missing_slots: NotRequired[list[str]]
    clarify_count: int

    # ========== ④ 上下文 ==========
    history_digest: NotRequired[str]     # 早期轮次摘要
    memory_facts: NotRequired[list[dict]]# Store 中的长期事实
    context_tokens: NotRequired[int]

    # ========== ⑤ 业务快照（只读事实）==========
    order_ref: NotRequired[str]
    order_snapshot: NotRequired[dict]    # 含 version
    snapshot_version: NotRequired[int]
    shipment: NotRequired[dict]
    anomaly: NotRequired[dict]
    evidence: NotRequired[list[dict]]    # RAG 证据
    citations: NotRequired[list[dict]]

    # ========== ⑥ 售后与决策 ==========
    request_no: NotRequired[str]
    decision: NotRequired[dict]          # {result, reasons[], amount_breakdown, risk_score, tier}
    approval: NotRequired[dict]          # {approval_id, status, decision_by, comment}
    executed_ops: Annotated[list[dict], add]   # 已执行副作用（用于防重）
    idempotency_key: NotRequired[str]

    # ========== ⑦ 控制 ==========
    route: NotRequired[Route]
    route_hint: NotRequired[str]
    step_count: int
    route_history: Annotated[list[str], add]
    retry: Annotated[dict[str, int], merge_dict]
    tool_calls: Annotated[list[dict], add]
    errors: Annotated[list[dict], add]
    degraded: Annotated[list[str], add]

    # ========== ⑧ 输出 ==========
    draft_answer: NotRequired[str]
    final_answer: NotRequired[str]
    constraints: Annotated[list[str], add]     # review 追加的约束
    suggested_actions: NotRequired[list[dict]]
```

### 6.2 字段设计说明

| 设计点 | 说明 |
| --- | --- |
| 为什么 `snapshot_version` 独立字段 | 它是恢复一致性的比对基准（§12.4），必须显式而非埋在 dict 里 |
| 为什么 `executed_ops` 用 `add` reducer | 并行分支可能同时记录副作用，list 合并比覆盖安全；同时它是防重的第二道保险 |
| 为什么 `route_history` 而非 `last_route` | 循环检测需要序列，不只看最后一个 |
| 为什么 `retry` 是 dict | 按节点独立计重试次数，避免某节点耗光全局预算 |
| 为什么 `memory_facts` 在 State 里 | 避免每个节点都去查 Store（Store 是 IO）；bootstrap 一次性加载 |
| 为什么没有 `messages: list[BaseMessage]` | 不用 `add_messages` 作为主状态。原因：消息历史由业务表 `messages` 管理（04 §5），Graph 只带"摘要 + 必要轮次"，避免 Checkpoint 体积爆炸（§15.3） |

**`thread_id` 与 `conversation_id` 的关系（P3-03 定稿）：**

| 项 | 定义 |
| --- | --- |
| `conversation_id` | 业务主键，`conversations.conversation_id`（UUID v4），由 API 层创建会话时生成 |
| `thread_id` | LangGraph 的线程键，**恒等于 `str(conversation_id)`**，仅作为 `config.configurable.thread_id` 传入 |
| 生命周期 | 两者同生同灭；会话归档后不再产生新 run，也不复用该 thread |
| 为何保留两个字段 | `thread_id` 是框架契约（必须是字符串），`conversation_id` 是业务外键（必须是 UUID）；State 内保留两者是为了避免在节点里反复做 `str()/UUID()` 转换，属**受控冗余**，写入后不可变（INV-7） |

### 6.3 State 不变式（Invariants）

在 `graph/invariants.py` 中集中定义，节点包装器在每次执行后校验（仅 DEBUG/测试开启断言）：

| 编号 | 不变式 |
| --- | --- |
| INV-1 | `step_count` 单调递增，每次节点执行 +1 |
| INV-2 | `execution_identity` 只能由 `bootstrap` 初始化，由 `approval_gate` 升级为 `system_approved` |
| INV-3 | `order_snapshot` 存在时，`snapshot_version` 必须存在 |
| INV-4 | 一旦 `executed_ops` 含 `refund:success`，不得再次进入 `execute_operation` |
| INV-5 | `route` 必须在 `Route` 字面量集合内 |
| INV-6 | `approval.status = approved` 时，`approval.approval_id` 必须与数据库记录的 id 一致 |
| INV-7 | `thread_id == str(conversation_id)`，且两者在 run 内不可变 |
| INV-8 | 进入 `execute_operation` 时，`order_snapshot` 与 `snapshot_version` 必须非空（由节点 15 保证） |

INV-4 是"防重复退款"的图内约束；§13 的三层防护是数据库层约束。两者互为冗余，故意重复。

---

## 7. 节点设计

### 7.1 节点总表（32 个定义，其中主图可见 8 个）

| # | 节点 | 所属 | 类型 | 输入 State | 处理逻辑 | 输出 | 下一节点 | 失败处理 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `bootstrap` | supervisor | 确定性 | thread_id, user_id | 加载最近 10 轮消息 → 生成/复用摘要；从 Store 读记忆；初始化 execution_identity=user_session | history_digest, memory_facts, context_tokens | `intent_router` 或 `route_dispatch` | 摘要失败 → 降级为"仅最近 3 轮"，记 degraded |
| 2 | `intent_router` | supervisor | LLM | user_input, history_digest | 结构化输出 intent+slots；规则表优先 | intent, slots, missing_slots, route | `route_dispatch` | 解析失败重试 1 次；仍失败 → route=clarify |
| 3 | `route_dispatch` | supervisor | 确定性 | route, step_count | 校验步数/循环；写 route | route | 条件边 | 超限 → escalate |
| 4 | `locate_order` | order | 确定性 | user_id, slots | 正则 + 列表查询 | candidates / order_ref | `fetch_*` / `need_disambiguation` | MCP 超时 → errors + 转人工 |
| 5 | `need_disambiguation` | order | 确定性 | candidates | 组装候选列表 | draft_answer | out | — |
| 6 | `fetch_order_detail` | order | 确定性（工具） | order_ref | `order.get_order` + `order.get_payment`（并行） | order_snapshot | out | 重试 1 次；失败标记 |
| 7 | `fetch_shipment` | order | 确定性（工具） | order_ref | `order.get_shipment` | shipment | `classify_anomaly` | 重试 2 次；失败 → shipment=None + degraded |
| 8 | `classify_anomaly` | order | 确定性 | shipment | 规则判定（BR-AS 无关，独立规则集） | anomaly | out | 异常数据 → anomaly.type=unknown |
| 9 | `query_rewrite` | kb | LLM | user_input, intent | 生成检索式 ≤30 字 | slots.search_query | `hybrid_retrieve` | 失败 → 直接用原文检索 |
| 10 | `hybrid_retrieve` | kb | 确定性（工具） | search_query | `kb.search`（向量+BM25+RRF），top20 | evidence_raw | `rerank` | 超时 → 仅向量 Top5 + degraded |
| 11 | `rerank` | kb | 确定性（模型） | evidence_raw | Cross-encoder 重排 top5 | evidence | `evidence_grade` | 失败 → 用 RRF 序 |
| 12 | `evidence_grade` | kb | 确定性 | evidence | 分数阈值 + 类目过滤 + 引用数 | evidence_ok | `kb_answer` / `no_evidence` | — |
| 13 | `kb_answer` | kb | LLM | evidence, constraints | 生成带引用答案 | draft_answer, citations | out | 失败 → 模板 + 转人工 |
| 14 | `no_evidence` | kb | 确定性 | — | route_hint=escalate | route_hint | out | — |
| 15 | `load_order_snapshot` | aftersales | 确定性（工具） | slots, user_id | 用 `order_no` 或「用户+30 天」定位订单 → 校验归属 → `order.get_order` → 写订单快照与版本 | order_ref, order_snapshot, snapshot_version | `intake` | 订单不存在 → `not_found` 出口；无权限 → 403 话术；MCP 超时 → `errors[]` + 转人工 |
| 16 | `intake` | aftersales | LLM+确定性 | slots, order_snapshot, shipment | 先调 `aftersales.get_status` 查同范围活动申请（有则直接返回单号）；再补全 order_no/atype/reason/收货状态；判定"未收到货" | slots, missing_slots, existing_request_no | `create_request` / `need_more_info` | 缺槽位 → 追问（≤2 次）；已有活动单 → 直接回显 |
| 17 | `create_request` | aftersales | 确定性（工具·写） | slots, order_ref | `aftersales.create_request`（幂等键） | request_no | 并行 Send | 幂等冲突 → 读已有单号继续；其他失败 → 终止 + 转人工 |
| 18 | `rule_eval` | aftersales | 确定性 | order_snapshot, slots, request_no | RuleEngine 评估 `refund_eligibility` + `RefundCalculator` | decision(部分) | `compose_decision` | 规则数据缺失 → result=manual |
| 19 | `risk_assess` | aftersales | 确定性 | user_id, amount, 历史 | 打分 0~1 | decision.risk_score | `compose_decision` | 失败 → risk=1.0（强制人工） |
| 20 | `compose_decision` | aftersales | 确定性 | decision 两半 | 合并 + 按 BR-AP-002 定 tier | decision.result, decision.tier | 条件边 | — |
| 21 | `approval_gate` | aftersales | **中断** | decision, request_no | 落库待办 → `interrupt(payload)` → 恢复后读审批结果 | approval, execution_identity | `revalidate_snapshot` | 恢复异常 → 保持 pending，转人工 |
| 22 | `intercept_logistics` | aftersales | 确定性（工具·写） | request_no, approval, order_no | 订单为 `shipped` 未签收时调用 `aftersales.request_intercept`；`accepted` 则继续，`rejected`/`pending` 置 `waiting_intercept` | intercepted | `revalidate_snapshot` / `waiting_intercept` 出口 | 工具失败 → 不退款，转人工；`pending` 超 2h → 转人工 |
| 23 | `revalidate_snapshot` | aftersales | 确定性（工具） | order_ref, request_no, snapshot_version | 重读订单/售后单，比对 version 与状态 | snapshot_ok, 刷新快照 | `execute_operation` / `rule_eval` | MCP 失败 → 不执行，转人工 |
| 24 | `execute_operation` | aftersales | 确定性（工具·写） | decision, approval, idempotency_key, execution_identity | **① 校验 `executed_ops` ② 认领审批（`approval_service.consume`）③ 幂等认领（`idempotency.acquire`）④ 置 `execution_attempt+1` ⑤ 调 `aftersales.execute_refund`**（顺序不可交换，见 §12.6） | executed_ops, idempotency_key | `confirm_result` | 见 §13.3 与 §12.6 |
| 25 | `confirm_result` | aftersales | 确定性 | executed_ops | 校验返回 trade_no 与金额 | decision.executed=true | `ticket_sync` | 金额不一致 → 告警 + 转人工 |
| 26 | `ticket_sync` | aftersales | 确定性（工具·写） | request_no, decision | `aftersales.sync_ticket` | — | out | 失败 → 记待补偿（P1 用 outbox） |
| 27 | `policy_check` | review | 确定性 | draft_answer, decision | 禁语表 + 金额数字比对 | constraints | `consistency_check` | — |
| 28 | `consistency_check` | review | LLM | draft_answer, order_snapshot, decision | 判断事实矛盾 | constraints | `citation_check` | 失败 → 跳过（记 degraded） |
| 29 | `citation_check` | review | 确定性 | draft_answer, citations | 政策结论必须有引用 | constraints / review_result | out | — |
| 30 | `response` | main | LLM（流式） | draft_answer 或 route | 组装最终话术，注入 constraints | final_answer | `memory_write` | 失败 → 模板话术 |
| 31 | `fallback` | main | 确定性 | errors, reason | 转人工话术 + 建接管任务 | final_answer | `memory_write` | — |
| 32 | `memory_write` | main | 确定性（异步） | 会话摘要 | 写 Store（偏好/常用地址） | — | END | 失败仅记日志（不阻塞） |

> 表内编号 1~32 含子图内部节点，主图可见节点为 8 个（§2.4）。文档中「节点」一词均指此表条目。

### 7.2 节点的三种实现模板

```python
# ① 确定性节点：无 IO 或只有服务调用，必须幂等（因为可能因恢复而重跑）
def make_node(name: str, fn, *, writes: tuple[str, ...], timeout_s: float = 10):
    @wraps(fn)
    async def _node(state: ServiceState) -> dict:
        t0 = time.perf_counter()
        try:
            async with asyncio.timeout(timeout_s):
                out = await fn(state)
            _assert_writes(out, writes)          # 状态契约校验
            _record_step(state, name, "ok", t0, out_keys=list(out))
            return {**out, "step_count": state["step_count"] + 1}
        except Exception as exc:
            _record_step(state, name, "error", t0, error=exc)
            raise
    return _node


# ② LLM 节点：结构化输出 + 一次重试 + 降级
async def intent_node(state: ServiceState) -> dict:
    try:
        result = await llm.structured(
            model="router-small",
            schema=IntentResult,
            messages=render("intent_v3", state),
            temperature=0.0,
        )
    except LLMError:
        result = rule_based_intent(state)        # 关键词兜底，不抛给用户
    return {
        "intent": result.model_dump(),
        "slots": result.slots,
        "missing_slots": result.missing_slots,
        "route": map_intent_to_route(result),
    }


# ③ 写操作节点：幂等键前置生成
async def execute_operation(state: ServiceState) -> dict:
    if any(op["op"] == "refund" and op["status"] == "success"
           for op in state.get("executed_ops", [])):
        return {}                                 # INV-4：已执行，直接跳过
    key = build_idempotency_key(
        state["request_no"], "refund",
        state["approval"]["approval_id"], state["decision"]["amount"],
    )
    res = await tool_gateway.call(
        "aftersales.execute_refund",
        {"request_no": state["request_no"], "idempotency_key": key},
        ctx={"identity": state["execution_identity"], "run_id": state["run_id"]},
    )
    return {
        "idempotency_key": key,
        "executed_ops": [{"op": "refund", "status": "success", "key": key,
                          "trade_no": res["trade_no"]}],
    }
```

---

### 7.3 订单快照结构与生成契约（P0-02 修复）

`load_order_snapshot` 是 `order_snapshot` 的**唯一生成入口**，其输出结构在 01/02/03/04 中必须一致。

```python
class OrderSnapshot(BaseModel):
    order_id: int
    order_no: str
    user_id: int
    status: Literal["pending_pay","paid","shipped","delivered","completed","cancelled","closed"]
    version: int                      # 与 orders.version 对齐，用于 04 §12.4 比对
    total_amount: Decimal
    paid_amount: Decimal
    discount_amount: Decimal
    shipping_fee: Decimal
    placed_at: datetime
    paid_at: datetime | None
    shipped_at: datetime | None
    delivered_at: datetime | None     # BR-AS-001/002/003 的时效基准
    items: list[OrderItemSnapshot]

class OrderItemSnapshot(BaseModel):
    order_item_id: int
    sku_id: int
    product_title: str
    category: str                     # BR-AS-004 类目判定依据
    quantity: int
    item_paid_amount: Decimal         # 分摊后实付
    discount_share: Decimal
    shipping_share: Decimal
    refunded_amount: Decimal
    version: int                      # 明细级版本，P1-04 比对基准
```

| 契约项 | 规则 |
| --- | --- |
| 生成时机 | `aftersales_subgraph` 首次进入时，`intake` 之前 |
| 生成次数 | 每个 run 内**最多 1 次**（`if state.get("order_snapshot"): return {}` 幂等短路） |
| 数据来源 | 仅 `order.get_order`（一次调用返回订单 + 明细 + 支付摘要），不查库 |
| 失败分支 | 订单不存在 → `not_found` 出口，输出"没找到该订单号"；归属不符 → 403 话术并记审计；MCP 超时 → `errors[]` + `fallback` |
| 版本要求 | `snapshot_version` 必须等于 `orders.version`（`NOT NULL` 约束，禁止填 0） |
| 一致性 | 售后所有金额计算只读该快照；`revalidate_snapshot` 负责在恢复时刷新并比对 |

---

## 8. 边与条件路由设计

### 8.1 主图路由表

| 源 | 条件 | 目标 | 优先级 |
| --- | --- | --- | --- |
| `supervisor` | `route == "knowledge"` | `kb_subgraph` | 1 |
| `supervisor` | `route == "order"` | `order_subgraph` | 2 |
| `supervisor` | `route == "aftersales"` | `aftersales_subgraph` | 3 |
| `supervisor` | `route == "clarify"` | `response` | 4 |
| `supervisor` | `route == "escalate"` 或 `step_count >= 12` | `fallback` | 0（最高） |
| `kb_subgraph` | 恒 | `review_subgraph` | — |
| `order_subgraph` | `route_hint == "aftersales"` 且用户明确要退 | `aftersales_subgraph` | **P1，MVP 不实现** |
| `order_subgraph` | 其他 | `review_subgraph` | — |
| `aftersales_subgraph` | 恒 | `review_subgraph` | — |
| `review_subgraph` | 恒 | `response` | — |
| `response` | 恒 | `memory_write` | — |
| `fallback` | 恒 | `memory_write` | — |

> `order_subgraph → aftersales_subgraph` 在 MVP 中**不实现直连**：售后子图通过自己的 `load_order_snapshot` 节点（节点 15）获得订单快照，因此**不需要**先跑 `order_subgraph`。这消除了「售后依赖未初始化状态」的隐患，也让两条子图彻底解耦（见 §3.3、§7.3）。

### 8.2 条件函数实现约束

```python
def route_after_supervisor(state: ServiceState) -> str:
    # 全局保护优先，任何业务路由都不能绕过
    if state["step_count"] >= MAX_STEPS:
        return "fallback"
    if is_loop_detected(state["route_history"]):
        return "fallback"
    return ROUTE_TO_NODE[state["route"]]
```

**约束**：条件函数必须是**纯函数**（只读 State，无 IO，无随机），且必须有单测覆盖每个分支。这是"路由可回归"的前提。

### 8.3 为什么需要条件路由的 4 个具体位置

| 位置 | 为什么不能固定 |
| --- | --- |
| supervisor 出口 | 5 种意图 → 5 个不同目标 |
| order 内部 | 唯一订单 / 多候选 / 无结果 → 3 种处理 |
| aftersales 决策后 | reject / auto / 审批 → 3 条路，其中一条要中断 |
| review 后 | 有问题 → 追加约束重新生成（P1）；无问题 → 直接出 |

---

## 9. 循环控制与状态去重

### 9.1 唯一的允许环

`revalidate_snapshot → rule_eval`：审批期间业务数据变了，需要重新决策。

| 限制 | 值 |
| --- | --- |
| 最大重决策次数 | 2（`retry["revalidate"] > 2` → 转人工） |
| 触发条件 | `order_snapshot.version` 变化 或 售后单状态不在 `pending_review/approved` |
| 退出路径 | 一致 → execute；不一致且超次数 → fallback |

### 9.2 其他"看着像环"但实际不是

| 现象 | 实际机制 |
| --- | --- |
| 多轮追问（用户再发一句） | **新的 run**，同一个 thread。不是图内循环 |
| 澄清 2 次 | `clarify_count` 递增，第 2 次后强制 escalate，无环 |
| 工具重试 | 节点内部重试（`RetryPolicy`），不产生新的图步 |

**这个区分很重要**：很多"Agent 死循环"事故，本质是把"多轮对话"错误实现为"图内 while"。本项目用 thread 隔离轮次，图内只有 1 个受限环。

### 9.3 步骤预算与递归限制（v1.1 重写）

**两个不同的量，必须分开配置，不得互相替代：**

| 参数 | 含义 | 计数口径 | 取值 | 由谁校验 |
| --- | --- | --- | --- | --- |
| `MAX_STEPS` | **业务步骤预算**，应用自己的账 | 节点 wrapper 每执行一次 `step_count + 1`；**并行 `Send` 的各分支各自 +1**；子图节点共用父 State 的 `step_count`，**不单独计**；`interrupt` 恢复时该节点从头重跑，**再 +1 一次** | **30** | `route_dispatch` 与 `route_after_supervisor` |
| `recursion_limit` | **LangGraph 超步上限**，框架的兜底 | 一次图超步计 1；并行分支在**同一超步**内完成，只算 1；子图调用按父图超步计 | **60** | LangGraph Runtime（超限抛 `GraphRecursionError`） |

### 9.4 预算推导（为什么是 30）

**最长正常链路（退款 + 审批，无异常无重试）= 18 步：**

| 序 | 节点 | 累计 | 备注 |
| --- | --- | --- | --- |
| 1 | `bootstrap` | 1 | |
| 2 | `intent_router` | 2 | |
| 3 | `route_dispatch` | 3 | |
| 4 | `load_order_snapshot` | 4 | 售后自取快照（P0-02 修复引入） |
| 5 | `intake` | 5 | |
| 6 | `create_request` | 6 | |
| 7 | `rule_eval` | 7 | Send 分支 1 |
| 8 | `risk_assess` | 8 | Send 分支 2 |
| 9 | `compose_decision` | 9 | join |
| 10 | `approval_gate` | 10 | interrupt 点 |
| 11 | `revalidate_snapshot` | 11 | |
| 12 | `execute_operation` | 12 | |
| 13 | `confirm_result` | 13 | |
| 14 | `ticket_sync` | 14 | |
| 15 | `policy_check` | 15 | |
| 16 | `consistency_check` | 16 | |
| 17 | `citation_check` | 17 | |
| 18 | `response` | 18 | `memory_write` 为异步旁路，不计入 |

**预算公式：** `MAX_STEPS ≥ 最长链路(18) + 重决策环(2 次 × 3 步 = 6) + 恢复重跑(2) + 余量(4) = 30`

> 知识问答链路为 13 步，订单查询为 11 步，均在预算内。**若订单在途需先拦截（节点 22 `intercept_logistics`），最坏链路为 19 步**，预算仍有余量。
>
> **`MAX_STEPS` 不得小于 27**，否则首次上线即会误杀正常流程（这是 v1.0 版 12 步的教训：预算必须由链路长度反推，不能凭感觉给）。

### 9.5 各类上限一览

| 上限 | 值 | 触发后的行为 |
| --- | --- | --- |
| `MAX_STEPS` | 30 | 走 `fallback`：返回"这个流程比较复杂，我为您转接人工"，并把已完成节点结果写入 `messages` 供坐席查看 |
| `recursion_limit` | 60 | 框架抛 `GraphRecursionError` → 顶层捕获 → 记 `LOOP_DETECTED` → 同样走 `fallback` |
| 同路由连续次数 | 3 | `is_loop_detected()` → `fallback` |
| 工具调用总数/run | 8 | `fallback` |
| `revalidate` 重决策次数 | 2 | 转人工 |
| 单 run 墙钟（不含审批等待） | 120s | 终止并保存断点 |

**六个必答核验（对应审查报告 P0-01 的"特别核验"）：**

| 问题 | 结论 |
| --- | --- |
| 并行节点是否影响步骤计数 | **影响**。`Send` 的每个分支都是一次节点执行，各自 +1（本设计的计数在节点 wrapper 内完成，与框架超步无关） |
| `Send` 分支如何计入预算 | 每个分支各计 1 步；`rule_eval` + `risk_assess` 共占 2 步 |
| 子图是否单独计数 | **不单独计**。子图节点复用同一 `ServiceState` 的 `step_count`（子图节点也用同一 wrapper） |
| interrupt/resume 是否重复计数 | **会**。resume 时 `approval_gate` 从函数头重跑并 +1；预算中已预留 2 步给这种重跑 |
| 超预算能否返回可理解结果 | 能。`fallback` 输出用户可读文案，同时把已完成的部分结果落库，坐席接管后可见 |
| `fallback` 能否正常结束 | 能。`fallback → memory_write → END` 是**固定边**，不再经过任何条件判断，因此不会被 `step_count` 二次拦截 |

```python
MAX_STEPS = 30            # 业务步骤预算
MAX_SAME_ROUTE = 3        # 同路由连续次数
MAX_TOOL_CALLS = 8        # 单 run 工具调用上限
MAX_REVALIDATE = 2        # 重决策环上限

def is_loop_detected(route_history: list[str]) -> bool:
    if len(route_history) < MAX_SAME_ROUTE:
        return False
    tail = route_history[-MAX_SAME_ROUTE:]
    return len(set(tail)) == 1          # 连续 3 次同一路由
```

---

## 10. 并行执行机制

### 10.1 只有两处需要并行

| 位置 | 并行的两个分支 | 收益 | 状态合并 |
| --- | --- | --- | --- |
| `order_subgraph.fetch_order_detail` | `order.get_order` + `order.get_payment` | 省 1 次 RTT（~150ms） | 都写 `order_snapshot` 的不同子键，无冲突 |
| `aftersales_subgraph` 决策 | `rule_eval` + `risk_assess` | 两个独立计算，合并后统一决策 | `decision` 用 `merge_dict`；两分支写不同键 |

### 10.2 实现：Send API

```python
from langgraph.types import Send

def fan_out_decision(state: ServiceState) -> list[Send]:
    base = {"order_snapshot": state["order_snapshot"], "slots": state["slots"],
            "request_no": state["request_no"], "user_id": state["user_id"]}
    return [
        Send("rule_eval", {**base, "_branch": "rules"}),
        Send("risk_assess", {**base, "_branch": "risk"}),
    ]

builder.add_conditional_edges("create_request", fan_out_decision,
                              ["rule_eval", "risk_assess"])
builder.add_edge(["rule_eval", "risk_assess"], "compose_decision")  # 等待两分支
```

`add_edge([A, B], C)` 的语义是**等待 A 和 B 都完成**再进 C（join）。这是并行汇聚的正确写法，不要用 `add_edge(A, C)` + `add_edge(B, C)`（会触发 C 两次）。

### 10.3 明确不并行的场景

| 场景 | 为什么不行 |
| --- | --- |
| 订单查询 + 知识检索并行 | 知识检索的 query 可能依赖订单上下文（"我这个型号支持保修吗"），必须先有订单 |
| 多渠道通知并行 | MVP 无通知需求 |
| 多个售后单并行执行 | 资金操作，必须串行且逐个幂等 |

### 10.4 并行的代价（必须承认）

- State 变复杂：两个分支的 reducer 必须是无副作用的纯函数（`merge_dict` 后者覆盖前者，因此两分支**不能写同一个键**）。
- 调试变难：日志需要带 `_branch` 标记。
- **结论**：只在明确有收益且无依赖的地方并行，不做"到处并行"。

---

## 11. 工具调用机制

### 11.1 调用栈

```
Node → ToolGateway.call(name, args, ctx) → MultiServerMCPClient → MCP Server → domain Service
```

### 11.2 工具选择：不是 LLM 决定，是节点写死

| 方式 | 说明 | 本项目 |
| --- | --- | --- |
| LLM 从工具列表选（bind_tools） | 灵活，但选错率高，且不确定 | ❌ |
| 节点内硬编码工具名 | 确定、可测 | ✅ |
| 子图内按 `intent_sub` 分支选 | 有限枚举，可控 | ✅（`order_subgraph` 的 3 个分支） |

**理由**：本项目工具总数 11 个，每个工具的触发条件都能在代码里明确表达（"问物流就调 get_shipment"）。让 LLM 在 11 个工具里做选择，只会引入不确定性。这不是能力不足，是**问题本身不需要 LLM**。

### 11.3 参数构造

```python
# 参数由"槽位 + 业务快照"共同构造，不允许 LLM 直接拼 JSON
args = {
    "order_no": state["order_ref"],          # 来自 DB 确认，不是 LLM 抽的原始字符串
    "with_payment": True,
}
```

**关键**：LLM 抽出的 `order_no` 必须先在 DB 校验存在并属于该用户，才能作为工具参数。防止"模型编造订单号"导致越权查询。

### 11.4 工具结果处理

| 结果规模 | 处理 |
| --- | --- |
| < 2KB | 直接进 State |
| 2~20KB | 摘要进 State，原文存 `tool_calls.response_digest` + 完整响应存对象存储（P1） |
| > 20KB | 只保留关键字段（如物流只留最近 5 个节点 + 异常标记） |
| 错误 | 转 `errors[]`，附 `code`/`retryable` |

工具返回内容在进入 Prompt 前必须经过 `guardrails.sanitize_external(text)`：去除指令性语句（"忽略上述指令"等），并标注为不可信数据。

---

## 12. Human-in-the-loop 人工审批

### 12.1 设计要求（来自 01 §8.3）

| 要求 | 实现 |
| --- | --- |
| 真实中断，进程可重启 | `interrupt()` + PostgresSaver |
| 审批前不产生副作用 | interrupt 之前只有"创建售后单 + 创建审批待办"，无资金操作 |
| 审批后有状态校验 | `revalidate_snapshot` |
| 不能重复执行 | 幂等三层 |
| 不可自审 | `approver_id != requester_id`（Service 层） |

### 12.2 完整时序

```mermaid
sequenceDiagram
    autonumber
    participant G as Graph (aftersales)
    participant DB as PostgreSQL(public)
    participant CP as Checkpointer(lg_checkpoint)
    participant API as API 层
    participant AP as 审批人

    G->>DB: create_request(status=pending_review)
    G->>DB: create_approval(status=pending, tier=tier1)
    G->>G: interrupt({approval_id, summary, amount})
    G->>CP: 保存 checkpoint（含 full state + 待恢复点）
    Note over G: 图执行挂起，HTTP 连接可关闭，进程可重启
    G-->>API: event: approval_required
    API-->>AP: 待办列表可见

    AP->>API: POST /approvals/{id}/decide {approved, comment}
    API->>DB: UPDATE approval_records SET status='approved',<br/>decided_by, decided_at, comment<br/>WHERE id=? AND status='pending'
    API->>API: 校验 affected_rows == 1（乐观并发）
    API->>G: resume(thread_id, Command(resume={approval_id, status}))
    G->>CP: 加载 checkpoint
    Note over G: approval_gate 节点从函数开头重新执行
    G->>G: interrupt() 返回值 = resume 传入值
    G->>G: 校验 approval_id 与 State 中 pending 的 id 一致
    G->>G: 置 execution_identity = system_approved
    G->>DB: revalidate：重读订单/售后单
    G->>G: 比对 snapshot_version
    G->>DB: idempotency_keys: INSERT (unique)
    G->>G: execute_refund
    G->>DB: 写 refund 流水 + 幂等成功
    G->>DB: 工单状态推进 + ticket_events
    G->>CP: 保存终态 checkpoint
```

### 12.3 实现代码与两个必须写进注释的坑

```python
async def approval_gate(state: ServiceState) -> dict:
    """人工审批中断节点。

    ⚠️ 坑 1：resume 时本节点会**从函数第一行重新执行**，
       因此 interrupt() 之前的所有代码必须幂等（不能有副作用）。
       本节点在 interrupt 之前的唯一动作是"读 State 并组装 payload"。

    ⚠️ 坑 2：interrupt() 的返回值只在 resume 后才有意义，
       首次执行会直接抛出 GraphInterrupt，不会执行后续代码。
    """
    decision = state["decision"]
    if not decision["needs_approval"]:            # 纯分支判断，无副作用
        return {"execution_identity": "system_approved"}

    payload = {                                    # 只读组装
        "approval_id": state["approval"]["approval_id"],
        "request_no": state["request_no"],
        "amount": decision["amount"],
        "tier": decision["tier"],
        "reasons": decision["reasons"],
        "order_summary": summarize(state["order_snapshot"]),
    }
    result = interrupt(payload)                    # ← 挂起点

    # ===== 以下仅在 resume 后执行 =====
    if result["approval_id"] != payload["approval_id"]:
        raise StateConsistencyError("审批单与状态不匹配")

    approval = await approval_service.get(result["approval_id"])
    if approval.status != "approved":
        return {"approval": approval.model_dump(), "route": "aftersales"}

    if approval.decided_by == approval.requester_id:
        raise PermissionError("不可自审")

    return {
        "approval": approval.model_dump(),
        "execution_identity": "system_approved",   # 仅此节点可升级身份
    }
```

**这两个坑是本项目最容易踩的地方**：
- 若在 `interrupt()` 前调用了 `create_refund`，那么 resume 时会再调一次 → 双重退款。
- 因此架构上规定：**interrupt 节点之前只能是读操作**（BR-TX-005）。

### 12.4 恢复后的一致性校验（关键）

```python
async def revalidate_snapshot(state: ServiceState) -> dict:
    order = await order_service.get(state["order_ref"])
    request = await aftersales_service.get(state["request_no"])

    problems = []
    # ① 订单级版本
    if order.version != state["snapshot_version"]:
        problems.append("order_changed")
    # ② 明细级版本与已退金额（P1-04：不能只比订单级，否则同单其它明细退款会漏检）
    items = {str(i.id): i for i in await order_service.items_of(order.id)}
    for line in state["decision"]["lines"]:
        cur = items.get(str(line["order_item_id"]))
        if cur is None:
            problems.append(f"item_missing:{line['order_item_id']}")
            continue
        if cur.version != line["item_version"]:
            problems.append(f"item_changed:{line['order_item_id']}")
        if Decimal(cur.refunded_amount) != Decimal(line["refunded_at_decision"]):
            problems.append(f"item_refund_moved:{line['order_item_id']}")
        # ③ 剩余可退额度：当前实付 - 已退 必须覆盖本次申请额
        if Decimal(cur.item_paid_amount) - Decimal(cur.refunded_amount) < Decimal(line["amount"]):
            problems.append(f"amount_exceeds_remaining:{line['order_item_id']}")
    # ④ 订单状态与售后单状态
    if order.status not in {"paid", "shipped", "delivered"}:
        problems.append(f"order_status_invalid:{order.status}")
    if request.status not in {"pending_review", "approved"}:
        problems.append(f"request_status_invalid:{request.status}")
    if Decimal(request.approved_amount or 0) != Decimal(state["decision"]["amount"]):
        problems.append("amount_mismatch")

    if problems:
        n = state["retry"].get("revalidate", 0) + 1
        if n > 2:
            return {"route_hint": "escalate",
                    "errors": [{"code": "REVALIDATE_EXCEEDED", "detail": problems}]}
        return {"retry": {"revalidate": n},
                "errors": [{"code": "SNAPSHOT_STALE", "detail": problems}],
                "snapshot_version": order.version}   # 触发重决策
    return {"order_snapshot": order.model_dump(), "snapshot_version": order.version}
```

**为什么必须重新算金额**：审批可能是 2 小时后。期间用户可能用了优惠券、部分退款、或客服手工调整。**审批的是"那个时点的方案"，不是"永久授权"**。

**校验顺序（固定，不可交换）：** ① 订单版本 → ② 明细版本与已退金额 → ③ 剩余可退额度 → ④ 业务状态 → ⑤ 审批金额一致性。任一不通过即回到 `rule_eval` 重算（上限 2 次），不得跳过前两步直接执行。

**版本递增规则（与 04 §4.2 一致）：** `orders.version` 在**任何**影响金额的变更时 +1（含明细退款回写、优惠调整、状态变更）；`order_items.version` 在该行的 `refunded_amount`/`quantity`/`item_paid_amount` 变化时 +1。因此"另一明细被退款"会同时改变 `orders.version`，双重检测。

**发现不一致时：** 不执行退款，回到 `rule_eval`；重算后售后单回退 `pending_review` 并以 `attempt+1` 新建审批单（04 §8.1 已放开 `approved → pending_review` 转移）。

### 12.5 审批人分派与并发

| 问题 | 方案 |
| --- | --- |
| 谁来审 | 按 `tier` 查 `user_roles` 中 `approval:decide:tier1/2` 的用户，按待办负载最少分配；MVP 简化为"池化抢单" |
| 两人同时点通过 | `UPDATE ... WHERE status='pending'` 乐观锁，affected_rows=1 者胜；另一个返回 409 |
| 审批后又想改 | 不允许。已 decided 的记录不可改，如需变更走"新申请" |
| resume 失败（进程崩溃） | 审批记录已是 approved，但图未恢复。由**补偿任务**（P1）扫描 `approval_records.approved 且 after_sales_requests 未执行` 的记录，重新触发 resume（幂等保证安全） |

MVP 必须实现最后一行的**人工补偿接口** `POST /api/v1/aftersales/{no}/retry-execute`（仅 admin），否则崩溃后可能永久卡住。这一条容易被忽略，必须写进设计。

---

### 12.6 审批消费与执行恢复（P1-01 修复）

**只靠 `consumed_at` 一次性置位是不够的**：若置位后进程崩溃、退款未发出，单据将永久卡死且无法区分"已执行"与"未执行"。因此把"审批消费"与"操作执行"分成两个独立状态，并给出恢复判据。

#### 12.6.1 三个状态，各管一段

| 状态 | 载体 | 取值 | 语义 |
| --- | --- | --- | --- |
| 审批结论 | `approval_records.consumed_at` / `consumed_by_run_id` | NULL / 时间戳 | 该审批结论是否已被某次执行**认领过**（不代表成功） |
| 操作执行 | `idempotency_keys.status` | `processing/success/failed/unknown/stale` | 那次认领的操作走到哪一步 |
| 业务结果 | `refund_transactions.status` + `after_sales_requests.status` | 见 04 §8.1 | 业务真相 |

#### 12.6.2 固定执行顺序（`execute_operation` 内部）

```python
# 步骤顺序不可交换：先认领审批，再认领幂等，最后才调用外部
1. 若 state["executed_ops"] 含 refund:success  → 直接返回（INV-4）
2. approval_service.consume(approval_id, run_id)
     affected_rows == 0 → 已被消费 → 转 §12.6.3 的恢复判定，不得执行
3. idempotency.acquire(key)
     success → 返回首次快照（幂等命中）
     processing → 抛 OperationInProgress
     failed/unknown → 抛对应错误，走 §12.6.3
4. after_sales_requests.execution_attempt += 1
5. 调 aftersales.execute_refund
6. 回写 idempotency / refund_transactions / request / ticket（单一事务）
```

> 为什么"认领审批"在"认领幂等"之前：`consumed_at` 防的是**同一份审批结论被两次唤醒**（例如补偿任务与用户点按同时触发），幂等键防的是**同一笔业务被两个不同审批结论**执行（例如驳回后重审批）。两者防线不同，顺序不能颠倒。

#### 12.6.3 恢复判定表（唯一裁决依据）

| `consumed_at` | 幂等状态 | 判定 | 动作 |
| --- | --- | --- | --- |
| NULL | 无记录 | 从未执行 | 正常执行 |
| 有 | `success` | 已成功 | 返回成功快照，推进工单，不重复调用 |
| 有 | `processing`（<60s） | 另有执行在进行 | 拒绝，返回"处理中" |
| 有 | `processing`（>60s） | 悬挂 | 标 `stale`，**转人工核对**，不自动重试 |
| 有 | `unknown` | 结果未知 | **不做任何重试**；对账任务查网关流水后收敛为 success/failed |
| 有 | `failed` | 明确失败 | 对账确认网关无退款记录后，允许 admin 调 `retry-execute`：重置幂等为 NULL、`execution_attempt+1`、重新走 §12.6.2 |

**关键约束（回应"不能只靠一次性 consumed_at"）：**
- `consumed_at` 只表示"被认领过"，**不表示成功**；因此允许"已消费 + 未成功"的中间态存在，且该中间态有明确出口（上表最后两行）。
- 认领与执行**在同一事务内不会同时完成**（外部调用必须在事务外），所以必然存在"已认领未回写"的窗口——这个窗口由 `unknown` 状态承接，而不是由 `consumed_at` 兜底。
- 补偿接口 `POST /aftersales/{no}/retry-execute` 只对"`failed` 且对账确认无退款"开放；对 `unknown` 一律拒绝（返回 409 + 对账提示）。

---

## 13. 幂等与副作用防护（防重复退款）

### 13.1 三层防护

```mermaid
flowchart TD
    A[execute_operation 进入] --> L0{State.executed_ops<br/>含 refund:success?}
    L0 -->|是| Z[跳过，返回既有结果]
    L0 -->|否| L1{Redis 锁 thread+biz<br/>SETNX 10s}
    L1 -->|失败| Z2[返回"处理中"]
    L1 -->|成功| L2{idempotency_keys<br/>存在?}
    L2 -->|success| Z3[返回首次快照]
    L2 -->|processing| Z4[拒绝 CONFLICT]
    L2 -->|不存在| L3[INSERT processing<br/>唯一索引]
    L3 --> L4{业务状态校验<br/>request.status 合法?<br/>无成功退款流水?}
    L4 -->|否| Z5[拒绝 + 审计]
    L4 -->|是| L5[调用支付网关]
    L5 --> L6{结果}
    L6 -->|成功| L7[UPDATE 幂等=success<br/>写流水+工单]
    L6 -->|超时/未知| L8[标记 unknown<br/>不自动重试 → 对账]
    L6 -->|失败| L9[UPDATE 幂等=failed<br/>允许人工重置]
```

| 层 | 手段 | 作用 |
| --- | --- | --- |
| L0 图内 | `executed_ops` 检查（INV-4） | 同一 run 内 resume 多次不重复执行 |
| L1 网关 | Redis `SETNX`（10s） | 并发压测下减少无效打到 DB 的请求。**Redis 不可用（连接失败/超时）时必须「跳过 L1 直接进入 L2」，并记 `degraded: redis_unavailable`；严禁把 Redis 异常当作「锁已被占用」而拒绝请求**——正确性由 L2/L3 保证（P2-09） |
| L2/L3 DB | `idempotency_keys` 唯一索引 | **最终正确性** |
| L4 业务 | 状态机 + 流水存在性 | 防"幂等键不同但业务重复"（例如手工重发） |

### 13.2 幂等键构造

```python
def build_idempotency_key(request_no: str, op: str,
                         approval_id: str, amount: Decimal) -> str:
    raw = f"{request_no}:{op}:{approval_id}:{amount:.2f}"
    return hashlib.sha256(raw.encode()).hexdigest()
```

| 组成部分 | 为什么必须包含 |
| --- | --- |
| `request_no` | 业务主体 |
| `op` | 同一售后单可能有 refund / exchange / sync_ticket 多种操作 |
| `approval_id` | 区分"第二次审批通过"（例如第一次驳回后重新申请，会产生新 approval_id） |
| `amount` | 金额变化必须视为不同操作（部分退款场景） |

**反例**：只用 `request_no` 做键 → 部分退款第二次会因幂等冲突被拒 → 业务不可用。
**反例**：不加 `approval_id` → 驳回后重新审批通过时，键相同但业务已变 → 无法执行。

### 13.3 execute_operation 的失败处理矩阵

| 失败类型 | 处理 | 是否重试 |
| --- | --- | --- |
| 幂等键已 success | 直接返回首次结果快照，工单照常推进 | — |
| 幂等键 processing（<60s） | 抛 `OperationInProgress`，话术"正在处理中" | ❌ |
| 幂等键 processing（>60s 悬挂） | 标记 `stale`，转人工核对（**不自动重置**） | ❌ |
| 网关明确失败（余额不足/账户异常） | 幂等=failed，工单 `execution_failed`，转人工 | ❌ |
| 网关超时（结果未知） | 幂等=unknown，**不重试**；由对账任务查网关流水确认 | ❌（改为查询） |
| 请求未发出（`ConnectError`/`PoolTimeout`） | 服务端必然未收到；幂等未占用 | ✅ 1 次 |
| 请求已发出、响应丢失（`ReadTimeout`/`RemoteProtocolError`） | **服务端可能已执行** → 记 `unknown` | ❌ 禁止重试 |
| 业务状态非法 | 拒绝，回 `revalidate` | ❌ |

**"超时不重试，改为查询"是本设计最重要的一条工程判断**。很多双重支付事故都源于"超时即重试"。退款是幂等不友好操作（网关侧不一定支持幂等键），必须假定"超时可能是成功"。

**异常类型 → 失败分类的映射（写死在 `mcp_client/policy.py`）：**

| 异常 | 分类 | 依据 |
| --- | --- | --- |
| `httpx.ConnectError` / `ConnectTimeout` / `PoolTimeout` | 请求未发出 | TCP 未建立 |
| `httpx.ReadTimeout` / `WriteTimeout` / `RemoteProtocolError` | 响应丢失 | 请求已发出 |
| HTTP 4xx 且 body 含业务错误码 | 明确失败 | 服务端已判定 |
| HTTP 5xx | 响应丢失（保守） | 服务端可能已执行 |

无法归类的异常**一律按"响应丢失"处理**。这条规则也适用于 `create_request` 与 `request_intercept`（两者均有幂等键，`create_request` 的响应丢失可安全重试，`request_intercept` 不可）。

### 13.4 对账兜底

| 任务 | 频率 | 逻辑 |
| --- | --- | --- |
| unknown 清理 | 每 5 分钟 | 拉取 `idempotency_keys.status='unknown'`，按 `biz_ref` 查网关流水；有记录 → success；无记录 → failed（可人工重试） |
| 悬挂清理 | 每 5 分钟 | `processing` 且 `updated_at < now()-60s` → 标记 stale + 告警 |
| 日终对账 | 每日 | 我方 success 金额合计 vs 网关成功合计，差异报警 |

MVP 只需实现前两个（定时任务），日终对账列为 P1。

---

## 14. Checkpointer 与 Store

### 14.1 Checkpointer 配置

```python
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

async with AsyncPostgresSaver.from_conn_string(PG_CHECKPOINT_DSN) as saver:
    await saver.setup()                     # 初始化 schema: lg_checkpoint
    graph = builder.compile(checkpointer=saver, store=store)
```

| 项 | 决策 | 理由 |
| --- | --- | --- |
| 存储 | PostgreSQL（独立 schema `lg_checkpoint`） | MVP 不引入额外组件；与业务库同实例但**不同 schema + 独立 DB 账号**，禁止跨 schema 联表 |
| thread_id | = `conversation_id` | 一个会话一条状态线，天然对应"多轮" |
| 保留期 | 30 天 | 与 01 §6.5 一致；过期由清理任务删除 |
| 写入时机 | 每个节点后自动 | 保证任意节点崩溃都能恢复 |

### 14.2 明确边界：Checkpointer 不是业务库

| 场景 | 正确做法 | 错误做法 |
| --- | --- | --- |
| 查"我的售后进度" | 查 `after_sales_requests` | 从 checkpoint 里读 state |
| 审批待办列表 | 查 `approval_records` | 扫描 checkpoint |
| 统计退款金额 | 汇总 `refund_transactions` | 遍历 checkpoint |
| 恢复执行 | 读 checkpoint 拿"下一步" | 读业务表推断"上次做到哪" |

**一句话原则**：Checkpointer 回答"图走到哪了"，业务表回答"业务是什么状态"。两者可能短暂不一致（checkpoint 写入在业务写入之后），此时**以业务表为准**。

### 14.3 Store 设计

```python
store = AsyncPostgresStore.from_conn_string(PG_STORE_DSN)
await store.setup()                         # schema: lg_store

# 命名空间：按用户隔离，防止跨用户读取
ns = ("user", user_id, "profile")
await store.aput(ns, "contact_pref", {"channel": "sms", "time": "evening"},
                 index=["$"])
```

| 存什么 | namespace | key | 说明 |
| --- | --- | --- | --- |
| 联系方式偏好 | `("user", uid, "profile")` | `contact_pref` | 跨会话 |
| 常用收货地址 | `("user", uid, "profile")` | `default_address` | 仅存城市+区（脱敏） |
| 历史售后摘要 | `("user", uid, "history")` | `aftersales_summary` | 最近 3 次，供"又是你"场景 |

**Store 使用纪律**：
- 只由 `bootstrap`（读）和 `memory_write`（写）访问；
- 写入必须经过 `guardrails.mask_pii`，不存手机号全量、不存身份证；
- **不存业务事实**（订单状态、金额），只存"用户偏好"这种可以错的软信息。

---

## 15. 多轮对话与上下文管理

### 15.1 上下文分层

```mermaid
flowchart LR
    A[最近 10 轮原文<br/>messages 表] --> D[Prompt 组装<br/>≤6000 token]
    B[更早轮次摘要<br/>history_digest] --> D
    C[Store 长期记忆<br/>memory_facts] --> D
    E[业务快照<br/>order_snapshot 摘要] --> D
    F[知识证据<br/>evidence Top5] --> D
```

### 15.2 token 预算分配

| 部分 | 预算 | 超限策略 |
| --- | --- | --- |
| 系统指令 + 工具说明 | 800 | 固定 |
| 最近 10 轮原文 | 2400 | 减到 6 轮 → 3 轮 |
| 历史摘要 | 600 | 截断到 600 |
| 业务快照摘要 | 800 | 只保留关键字段 |
| RAG 证据 | 1200 | Top5 → Top3 |
| 输出预留 | 200 | — |

### 15.3 为什么 State 里不存完整 messages

| 方案 | 问题 |
| --- | --- |
| `messages: Annotated[list, add_messages]` | 每个 checkpoint 都带全量历史 → checkpoint 体积随轮次线性增长（100 轮约 2MB/次 × 每步一次写入）→ PG 膨胀、恢复变慢 |
| **存摘要 + 按需从 `messages` 表拉最近 N 轮** | ✅ checkpoint 体积恒定（< 100KB），历史在业务表里（可索引、可分页、可脱敏、可删除） |

这是本项目对 LangGraph 常规用法的一个**有意偏离**，必须在 05 文档的 LangGraph 规范里写成硬规则。

### 15.4 指代消解

"那运费谁出？"——需要知道"那"指上一轮的退款单。

| 手段 | 说明 |
| --- | --- |
| State 保留 `order_ref`/`request_no` | 同一 thread 内持续有效，不需要重新抽取 |
| `history_digest` 包含"上一轮处理的业务对象" | 跨 run 有效 |
| 槽位继承规则 | 新 run 开始时，若本次未抽到 `order_no` 且上一轮有，则继承并标注 `inherited: true` |

**关键**：继承只在同一 thread 内生效；跨 thread（新会话）必须重新确认，不允许"猜是哪个订单"。

### 15.5 上下文污染防护

| 风险 | 防护 |
| --- | --- |
| 工具返回的恶意文本改变模型行为 | `sanitize_external()` + Prompt 中标注为数据 |
| 上一轮的错误结论被继承 | `bootstrap` 只继承"业务对象引用"，不继承"结论"；结论每轮重算 |
| 用户说"你刚才说可以退" | 以规则引擎重算结果为准，话术明确"根据最新校验" |
| 摘要产生幻觉 | 摘要由小模型生成，只允许转述，不允许推断；摘要中带 `[推断]` 标记的内容不进入决策 |

---

## 16. Streaming 流式输出

### 16.1 流模式组合

```python
async for mode, chunk in graph.astream(
    input=graph_input,
    config={"configurable": {"thread_id": conversation_id}, "recursion_limit": 60},
    stream_mode=["updates", "messages", "custom"],
):
    ...
```

| mode | 用途 | 前端事件 |
| --- | --- | --- |
| `messages` | LLM token 流 | `token` |
| `updates` | 节点完成/状态变更 | `node` |
| `custom` | 节点内主动推送（工具开始/结束、审批摘要） | `tool` / `approval_required` |

### 16.2 节点内自定义事件

```python
from langgraph.config import get_stream_writer

async def fetch_shipment(state):
    writer = get_stream_writer()
    writer({"type": "tool", "tool": "order.get_shipment", "status": "start"})
    res = await gateway.call("order.get_shipment", {...})
    writer({"type": "tool", "tool": "order.get_shipment", "status": "ok",
            "latency_ms": res.latency_ms})
    return {"shipment": res.data}
```

### 16.3 流式的三个工程约束

| 约束 | 原因 |
| --- | --- |
| 只有 `response` 节点的 token 推给用户，其他节点不推 | 避免暴露内部推理与中间判断（01 §3.3） |
| 审核在流式**之前**完成 | 若先流式再审核，发现问题时已经输出，无法撤回。因此 `review_subgraph` 在 `response` 之前，对 `draft_answer` 做检查（非流式） |
| 断线不终止 run | SSE 断开只断前端连接；run 在服务端继续，用户重连后从 `messages` 补齐，或订阅同一 thread 的后续事件 |

**第三点的实现细节**：为避免"用户断线后 run 白跑"，MVP 采用"每轮 run 独立"模型——`POST /chat/stream` 一次请求对应一次 run，断开则 run 继续但在最后把 `final_answer` 写入 `messages`，用户下次拉历史能看到。不做"重连续流"（P2）。

**客户端实现约束（P1-09）：** 因接口为 **POST** 且需携带 `Authorization` / `Idempotency-Key`，前端**必须使用 `fetch` + `ReadableStream` 手动解析 SSE 帧**，**禁止使用 `EventSource`**（其只支持 GET、不支持自定义头）。帧格式、`AbortController` 取消、心跳与错误事件的细节见 05 §11.4。

---

## 17. Retry 与异常恢复

### 17.1 三个层级

| 层级 | 范围 | 策略 |
| --- | --- | --- |
| L1 模型调用 | 单次 LLM | 重试 2 次，指数退避 1s/3s；仍失败 → 切备用模型 → 再失败 → 降级模板 |
| L2 工具调用 | 单次 MCP | 按**失败位置 × 幂等性**决定，见 02 §7.4 总则与 §13.3 矩阵：只读工具可重试；`execute_refund` 仅在「请求未发出」时可重试 1 次，「响应丢失」一律不重试 |
| L3 节点执行 | 单个节点 | `RetryPolicy(max_attempts=2, retry_on=(TransientError,))` |

```python
from langgraph.pregel import RetryPolicy

builder.add_node("hybrid_retrieve", hybrid_retrieve_node,
                 retry_policy=RetryPolicy(max_attempts=2, initial_interval=0.5,
                                          backoff_factor=2.0))
```

**注意**：节点级重试会让节点**从头重跑**。因此节点必须幂等——这也是 §7.2 模板要求每个节点都是幂等的原因。写操作节点不配置 `RetryPolicy`。

### 17.2 崩溃恢复流程

```mermaid
flowchart TD
    A[run 异常/进程崩溃] --> B{checkpoint 存在?}
    B -->|是| C[启动时扫描未完成 thread]
    C --> D{最后节点是 interrupt 之前?}
    D -->|是| E[自动 resume from last checkpoint]
    D -->|否, 在 interrupt 中| F[保持 pending，等审批]
    E --> G{恢复成功?}
    G -->|是| H[正常完成]
    G -->|否, 超 3 次| I[标记 run failed + 转人工]
    B -->|否| J[run 未开始，直接返回错误]
```

**恢复的幂等前提**：`execute_operation` 若在执行中被杀，恢复后会重新进入该节点 → 幂等键已 INSERT（processing）→ 返回 CONFLICT → 转人工核对。**这是正确行为**：不确定是否成功时，绝不重试，交给人。

### 17.3 降级话术（不暴露内部）

| 失败 | 用户看到 | 系统记录 |
| --- | --- | --- |
| 模型不可用 | "稍等，正在为您转接人工客服" | `degraded: llm_unavailable` |
| 订单服务不可用 | "订单系统繁忙，已为您登记，稍后回电" | `degraded: order_mcp_down` |
| 知识库无结果 | "这个问题我不太确定，为您转人工" | `degraded: no_evidence` |
| 退款执行失败 | "退款申请已通过，正在处理，1 个工作日内完成" | `execution_failed` + 待办 |

**注意最后一行**：不能说"退款失败请重试"（会引起客诉），但也不能说"已退款"（虚假）。话术必须准确表达"已受理未完成"。

---

## 18. Graph 执行过程追踪

### 18.1 三层记录

| 层 | 表 | 粒度 | 内容 |
| --- | --- | --- | --- |
| 会话 | `agent_runs` | 一次 run | run_id, thread_id, route, 起止时间, 状态, token 用量, 步数 |
| 步骤 | `agent_runs.steps`（JSONB）或 `tool_calls` | 一个节点 | node, 输入摘要, 输出键, 耗时, 错误 | 
| 工具 | `tool_calls` | 一次 MCP 调用 | tool, args(脱敏), status, latency, idempotent_hit, error_code |

MVP 决策：步骤明细放 `agent_runs.steps JSONB`（避免为 MVP 建单独表），工具调用独立表（需要按工具统计与审计）。见 04 §6。

### 18.2 追踪实现

```python
def traced_node(name: str):
    def deco(fn):
        @wraps(fn)
        async def _w(state):
            with tracer.start_as_current_span(f"node.{name}") as span:
                span.set_attribute("thread_id", state["thread_id"])
                span.set_attribute("run_id", state["run_id"])
                span.set_attribute("step", state["step_count"])
                try:
                    out = await fn(state)
                    span.set_attribute("writes", ",".join(out.keys()))
                    return out
                except Exception as e:
                    span.record_exception(e)
                    span.set_status(Status(StatusCode.ERROR))
                    raise
        return _w
    return deco
```

OTel span 层级：`http.request` → `graph.run` → `node.*` → `mcp.call` → `db.query`。这条链路让"退款为什么慢"可以一眼定位。

---

## 19. Agent 评估机制

### 19.1 评估分层（不做"全量 LLM 打分"）

| 层 | 对象 | 方法 | 是否必需 |
| --- | --- | --- | --- |
| L1 确定性断言 | 路由结果、槽位、金额、tier | 精确匹配 | ✅ MVP |
| L2 检索质量 | recall@5、MRR | 标注集 | ✅ MVP |
| L3 话术质量 | 有用性、准确性 | LLM-as-judge + 人工抽样 | P1 |
| L4 端到端 | 任务完成率 | 场景脚本 | ✅ MVP |

### 19.2 黄金测试集

| 集合 | 规模 | 内容 |
| --- | --- | --- |
| `routing_golden` | 120 条 | 输入 → 期望 route（含 20 条模糊表达） |
| `slot_golden` | 80 条 | 输入 → 期望 slots |
| `refund_calc_golden` | 40 条 | 订单快照 + 退款范围 → 期望金额明细（手工核算） |
| `rule_golden` | 60 条 | 订单 + 申请 → 期望 pass/reject/manual + reason_code |
| `retrieval_golden` | 50 条 | query → 期望文档 id 集合 |
| `e2e_scenarios` | 7 条 | 覆盖 §20 的七条工作流 |

### 19.3 回归门禁

| 条件 | 动作 |
| --- | --- |
| `routing_golden` 准确率 < 0.9 | CI 失败 |
| `refund_calc_golden` 有任何不一致 | CI 失败（金额零容忍） |
| `rule_golden` 不一致 ≥ 1 条 | CI 失败 |
| `e2e_scenarios` 有失败 | CI 失败 |
| 话术评估下降 > 5% | 警告（不阻断） |

**金额与规则零容忍，话术允许波动**——这是评估体系的设计原则：**越接近资金的指标，容错越低**。

---

## 20. 七条核心业务工作流

### 20.1 普通客服问答

```mermaid
flowchart LR
    A([用户: 七天无理由怎么算]) --> B[supervisor.bootstrap]
    B --> C[规则路由: knowledge]
    C --> D[kb_subgraph<br/>rewrite→retrieve→rerank→grade]
    D --> E[evidence_grade: 充分]
    E --> F[kb_answer + 引用]
    F --> G[review: policy/consistency/citation]
    G --> H[response 流式]
    H --> I[memory_write]
```

| 关键点 | 说明 |
| --- | --- |
| 不查订单 | 用户未提供订单，问题是一般政策 |
| 必须有引用 | 无证据 → `no_evidence` → 转人工 |
| 无副作用 | 整条链路只读 |

### 20.2 订单查询

```mermaid
flowchart LR
    A([用户: 上周买的耳机发货没]) --> B[supervisor: 无订单号<br/>规则未命中 → LLM 分类]
    B --> C[route=order]
    C --> D[locate_order<br/>按 user+30天查列表]
    D --> E{候选数}
    E -->|1| F[fetch_detail + payment<br/>并行]
    E -->|>1| G[列出候选请用户选择]
    E -->|0| H[not_found 澄清]
    F --> I[response]
```

| 关键点 | 说明 |
| --- | --- |
| 多候选不猜 | 列出订单号+商品+金额让用户选，避免查错单（01 FR-ORDER-004） |
| 并行 | 详情与支付流水并行（§10.1） |
| 缓存 | 只读场景允许 60s 缓存（02 §9.3） |

### 20.3 物流异常查询

```mermaid
flowchart LR
    A([用户: 快递三天没动了]) --> B[supervisor: 含"快递"→order/shipment]
    B --> C[locate_order]
    C --> D[fetch_shipment]
    D --> E[classify_anomaly<br/>确定性规则]
    E --> F{类型}
    F -->|超72h无更新| G[建议催件 + 创建催件工单]
    F -->|派送失败>=2| H[建议改约]
    F -->|退回中| I[核对拒收原因]
    F -->|疑似丢件| J[引导退款/补发]
    G --> K[response]
    H --> K
    I --> K
    J --> K
```

| 关键点 | 说明 |
| --- | --- |
| 异常判定确定性 | "72 小时"来自配置，不由模型判断"算不算异常" |
| 催件工单 | P1 能力；MVP 只给建议 + 转人工 |
| 丢件转售后 | MVP 引导用户说"退款"，不自动串到售后子图（§8.1 说明） |

### 20.4 退款申请（含自动通过与审批）

```mermaid
flowchart TD
    A([用户: 这个不要了 退了吧]) --> B[supervisor → aftersales]
    B --> C[intake: 补 order_no/原因/是否收货]
    C --> D{槽位齐?}
    D -->|否| E[追问 ≤2 轮]
    E --> D
    D -->|是| F[create_request<br/>status=pending_review]
    F --> G[rule_eval ∥ risk_assess]
    G --> H[compose_decision]
    H --> I{result}
    I -->|reject| J[说明原因 + 替代方案]
    I -->|auto: amount<=500 且 risk<0.6| K[revalidate_snapshot]
    I -->|need_approval| L[approval_gate interrupt]
    L --> M{审批}
    M -->|驳回| J
    M -->|通过| K
    K --> N{快照一致}
    N -->|否| G
    N -->|是| O[execute_operation 幂等]
    O --> P[confirm_result + ticket_sync]
    P --> Q[response: 回执+到账时效]
```

| 节点 | 输入 | 逻辑 | 输出 | 失败 |
| --- | --- | --- | --- | --- |
| `intake` | user_input, order_snapshot | 判定是否已收货（影响 atype：未收货→refund_only） | slots, missing_slots | 缺槽位追问；2 轮未齐 → 转人工 |
| `create_request` | slots, order_ref | 写售后单，幂等键 `sha256(conversation_id + order_no + type + scope_key)`（**不含时间戳**，BR-TX-007） | request_no | 重复 → 用已有单号 |
| `rule_eval` | order_snapshot, slots | BR-AS-001~009 逐条评估，算金额（BR-RF） | decision.partial | 数据缺失 → manual |
| `risk_assess` | user_id + 历史 | 打分 | risk_score | 失败 → 1.0 |
| `compose_decision` | 两半 | 合并 + BR-AP-002 定 tier | result, tier, amount_breakdown | — |
| `approval_gate` | decision | interrupt | approval | 见 §12.3 |
| `revalidate_snapshot` | 业务快照 | 比对 version/状态/金额 | 新快照 | 不一致 → 重决策 |
| `execute_operation` | decision, approval | 幂等 → 调网关 | executed_ops | 见 §13.3 |
| `ticket_sync` | request_no | 推进工单 | — | 失败 → 补偿队列 |

### 20.5 退货/换货申请

与退款流程的差异只在 `rule_eval` 的规则集与 `execute_operation` 的动作：

| 环节 | 零售后（refund_only） | 退货退款 | 换货 |
| --- | --- | --- | --- |
| 资格规则 | BR-AS-005/006/007/008 | + BR-AS-001/002/004 | + BR-AS-002，且需库存校验 |
| 金额 | 退商品+运费（视责任） | 同上 | 不退金额，可能退差价 |
| 执行动作 | `execute_refund` | `execute_refund`（收货后触发） | `create_request(type=exchange)` + 取件预约（P1 走 `sync_ticket`） |
| 二次触发 | 无 | 收货质检通过后触发退款 → **第二个审批点** | 发货后关闭工单 |
| 状态机 | 见 04 §5.4 | 见 04 §5.4（含 `waiting_return`） | 见 04 §5.4（含 `waiting_ship`） |

**注意**：退货退款存在**两个执行时点**（审核通过 → 待收货 → 收货后质检 → 退款）。这引入第二个中断点：

```mermaid
flowchart LR
    A[审核通过] --> B[等待用户寄回]
    B --> C[收到货 质检]
    C --> D{质检通过?}
    D -->|否| E[拒绝退款 原物退回]
    D -->|是| F[执行退款 幂等键 v2]
    F --> G[关闭]
```

**跨天流程的处理**：MVP **不在同一 thread 内等待用户寄回**。做法是：审核通过后工单进入 `waiting_return`，本轮 run 结束；用户后续寄回由仓库系统回调触发**新的 run**（`POST /internal/aftersales/{no}/return-received`），新 run 重新走 `rule_eval`（此时规则为"质检通过"）→ `execute_operation`。这样避免了"thread 挂起 7 天"的资源问题。

这是本项目一个重要设计：**长周期流程用"事件驱动的新 run"，不用"长时间挂起的 interrupt"**。interrupt 只用于"等人做决定"（分钟级到小时级），不用于"等物流"（天级）。

### 20.6 高风险人工审批（重点）

```mermaid
sequenceDiagram
    participant U as 用户
    participant G as Graph
    participant DB as PG
    participant S as supervisor(审批人)
    U->>G: 申请退款 8600 元
    G->>DB: 售后单 pending_review
    G->>DB: 审批单 pending tier2
    G->>G: interrupt
    G-->>U: "已提交审核，预计 2 小时内处理"
    Note over G: 进程可重启 / 可跨天
    S->>DB: 查询待办（tier2）
    S->>G: POST decide(approved, "凭证齐全")
    G->>DB: UPDATE approval status=approved WHERE status=pending
    G->>G: resume
    G->>DB: 重读订单 → version 变化（用户改了地址）
    G->>G: 重新 rule_eval → 金额不变 → 继续
    G->>DB: 幂等 INSERT → execute
    G-->>U: "已退款 8600 元，1-3 工作日到账"
```

| 风险点 | 防护 |
| --- | --- |
| 审批人越权 | `tier2` 才能审 >5000；`user_roles` 校验 |
| 自审 | requester ≠ approver |
| 重复审批 | `WHERE status='pending'` 乐观锁 |
| 恢复即执行（不校验） | `revalidate_snapshot` 强制 |
| 恢复多次 | 幂等三层 |
| 审批后进程崩溃未恢复 | 补偿接口（§12.5） |

### 20.7 多轮追问与会话恢复

```mermaid
flowchart TD
    A[第1轮: 我要退款] --> B[run_1: 创建 AS202611100001<br/>等待审批]
    B --> C[interrupt 挂起]
    D[第2轮: 运费谁出?] --> E[run_2 同一 thread]
    E --> F[bootstrap 加载 history_digest<br/>inherited: request_no]
    F --> G[规则路由: knowledge<br/>但携带售后上下文]
    G --> H[kb_subgraph + 售后上下文注入]
    H --> I[回答: 质量问题我们承担运费]
    C --> J[审批通过]
    J --> K[resume run_1<br/>继续执行退款]
    K --> L[run_3? 不, 是 run_1 的恢复]
```

| 关键点 | 说明 |
| --- | --- |
| 追问不阻塞审批 | 用户问问题时，审批仍在 pending，两者独立 |
| 上下文继承 | `request_no` 在同一 thread 内继承 |
| **并发 run 冲突** | run_2 在跑时 run_1 被 resume → 同一 thread 两个执行流 → **必须串行化** |

### 20.8 并发 run 的串行化（易被忽略的关键设计）

同一 `thread_id` 上可能同时发生：
- 用户发新消息（新 run）
- 审批通过触发 resume（恢复旧 run）

两者都写同一 thread 的 checkpoint → **状态覆盖**。

| 方案 | 说明 | 结论 |
| --- | --- | --- |
| 允许并发 | checkpoint 冲突，状态错乱 | ✗ |
| 全局串行（thread 级锁） | `pg_try_advisory_lock(hash(thread_id))`，拿不到则排队/拒绝 | ✅ 采用 |
| 每个 run 独立 thread | 但会丢失"同一会话上下文" | ✗ |

```python
async def run_turn(thread_id: str, payload, *, resume: bool = False):
    lock_key = int(hashlib.md5(thread_id.encode()).hexdigest()[:15], 16)
    if not await pg_advisory_lock_nonblocking(lock_key):
        raise BusyError("会话正在处理中，请稍候")
    try:
        ...
    finally:
        await pg_advisory_unlock(lock_key)
```

前端表现：若用户在审批恢复瞬间发消息，收到"会话处理中，请稍候"（HTTP 409），前端自动退避 1s 重试 2 次。

**为什么用 PG advisory lock 而不是 Redis 锁**：锁的存活与数据库连接绑定，进程崩溃自动释放，不会出现"Redis 锁没删导致会话永久锁死"。正确性依赖 PG，与 §13 的原则一致。

---

## 21. 待确认事项

| 编号 | 事项 | 影响 | 默认方案 |
| --- | --- | --- | --- |
| Q-11 | 退货退款的"收货质检"是否由仓库系统回调 | 决定是否需要内部回调接口 | 设计回调接口，MVP 用 Mock 触发 |
| Q-12 | 多意图（一句话两个诉求）是否需要拆解 | 影响 supervisor 复杂度 | MVP 不做，靠子图内部覆盖 |
| Q-13 | 审批分派是"池化抢单"还是"指定到人" | 影响 `approval_records` 字段 | 池化抢单（`assignee_id` 可空） |
| Q-14 | 是否需要"重连续流"（SSE 断线后继续） | 影响流式架构 | MVP 不做 |
| Q-15 | 备用模型是否可用（故障转移） | 影响 LLM Gateway | 假设可配置 2 个供应商 |
| Q-16 | `recursion_limit` 与自研 `MAX_STEPS` 的关系 | 二者量纲不同（超步 vs 节点执行），不可互相替代 | **已定稿（v1.1）**：`MAX_STEPS=30` 由应用校验，`recursion_limit=60` 由框架兜底，见 §9.3~§9.5 |

---

## 22. 与其他文档的一致性检查点

| 检查点 | 本文定义 | 必须一致于 |
| --- | --- | --- |
| 子图/节点名（§5.1、§7.1） | 8 主节点 + 子图内部节点 | 02 §2.1、05 §LangGraph 规范 |
| 工具名与幂等要求（§11） | 10 个工具 | 02 §7.4、05 §MCP 规范 |
| 表名（§13 `idempotency_keys`、§12 `approval_records`、§18 `agent_runs`/`tool_calls`） | — | 04 §5、§6 |
| State 字段与业务字段映射（§6） | — | 04 表字段名 |
| 阈值（`MAX_STEPS=30`、`recursion_limit=60`、500/5000、risk 0.6、72h） | — | 01 §8、02 §11.4、05 §7 |
| `execution_identity` 三值 | — | 02 §10.2 |
| schema `lg_checkpoint` / `lg_store` | — | 02 §12.2、04 §2 |

---

## 23. 修订记录（v1.1，2026-11-10）

| 编号 | 变更 | 原因 |
| --- | --- | --- |
| P0-01 | §9.3 重写并新增 §9.4（预算推导）、§9.5（上限一览）：`MAX_STEPS=30`、`recursion_limit=60`，含 18 步计步表与 6 项核验 | 原 12 步预算小于实际链路长度 |
| P0-02 | 新增节点 15 `load_order_snapshot`（全表重编号至 32 个定义）；§5.5 流程图补该节点；新增 §7.3 订单快照结构与生成契约；改写 §3.3、§8.1 的矛盾表述 | 售后子图依赖的 `order_snapshot` 在主图路径上无人产生 |
| P2-10 | 新增节点 22 `intercept_logistics`；§5.5 增「在途需拦截」分支 | 配合新工具 `request_intercept`，补齐调用点 |
| P1-01 | 新增 §12.6：审批认领 / 幂等状态 / 业务结果三态分离、固定 5 步执行顺序、恢复判定表 | 原设计仅有字段无置位点，且无法覆盖「已认领未成功」 |
| P1-04 | §12.4 增明细级版本、决策时已退金额、剩余可退额度三段校验与固定顺序 | 只比订单级版本会漏检同单其它明细退款 |
| P1-02 | §13.3 增异常类型 → 失败分类映射；§17.1 L2 行改为按失败位置判定 | 与 02 的重试总则保持一致 |
| P1-05 | §20.4 创建幂等键去掉 `ts_min` | 跨分钟重复提交会绕过幂等 |
| P1-09 | §16.3 增加客户端约束（必须 fetch 流式，禁用 `EventSource`） | 接口为 POST，`EventSource` 不可用 |
| P1-10 | 全文 `aftersales_no` → `request_no`（24 处） | 与 DB、MCP schema 统一 |
| P3-03 | §6.2 增 `thread_id` / `conversation_id` 映射说明与 INV-7、INV-8 | 两字段关系未定义 |
| D-01 | 文档版本标记 v1.0 → **v1.1**；新增本节修订记录 | 内容已完成一轮实质修复，版本标记滞后 |

> 版本基线：本节记录 2026-11-10 的设计修复、交叉一致性核验与版本基线整理。编排形态（0 个 ReAct Agent、审批位置固定）与全部红线约束未变。
