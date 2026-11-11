"""主图基础节点：bootstrap / intent_router / route_dispatch / response / fallback。"""
from __future__ import annotations

import re

from smartsvc.config import get_settings
from smartsvc.graph.state import ServiceState

ORDER_NO_RE = re.compile(r"ORD\d{10,20}")
AFTERSALES_KW = ("退", "换", "修", "坏", "不对", "退款", "退货", "售后")
HUMAN_KW = ("转人工", "人工客服", "人工", "真人客服")
KB_KW = ("政策", "规则", "怎么退", "如何退", "多久", "保修", "条款", "运费", "质保")


async def bootstrap(state: ServiceState) -> dict:
    """上下文准备：只做轻量初始化（真实历史摘要由 messages 表按需加载）。

    degraded 是 operator.add 累加字段，多轮 run 会共享 State，
    必须判重，否则 "llm_unavailable" 会逐轮堆积。
    """
    if get_settings().llm_api_key:
        return {}
    already = "llm_unavailable" in (state.get("degraded") or [])
    return {} if already else {"degraded": ["llm_unavailable"]}


INTENT_ROUTE_MAP = {
    "aftersales_request": "aftersales",
    "order_query": "order",
    "logistics_query": "order",
    "refund_inquiry": "order",
    "kb_qa": "kb",
    "human_request": "human",
}

LLM_ROUTE_HYSTERESIS = 0.75   # LLM 置信度阈值：低于此值不采信 LLM 路由


async def intent_router(state: ServiceState) -> dict:
    """意图识别：规则优先（零成本、确定性）；LLM 增强路径仅做覆盖判断。

    策略：
    1. 规则命中（售后关键词+订单号）→ 直接 aftersales，不走 LLM（省钱且稳定）；
    2. 规则未命中且 LLM 可用 → classify_intent 结构化识别（枚举校验失败安全降级）；
    3. LLM 意图映射到路由（INTENT_ROUTE_MAP），低置信度仍落 fallback；
    4. 全部失败 → fallback（chat 层还有规则 _answer 二级兜底）。
    """
    text = state.get("user_input") or ""
    m = ORDER_NO_RE.search(text)
    order_no = state.get("order_no") or (m.group(0) if m else "")
    hit = any(k in text for k in AFTERSALES_KW)

    # 转人工（确定性最高，优先于一切规则）
    if any(k in text for k in HUMAN_KW):
        return {"intent": {"name": "human_request", "confidence": 0.99,
                           "order_no": order_no},
                "order_no": order_no, "route": "human",
                "route_history": ["intent"]}

    if hit and order_no:
        intent = {"name": "aftersales_request", "confidence": 0.9, "order_no": order_no}
        return {"intent": intent, "order_no": order_no, "route": "aftersales",
                "route_history": ["intent"]}

    # 知识库问答：政策/流程咨询（即使含"退货"字样，无订单号时按咨询处理）
    if any(k in text for k in KB_KW):
        return {"intent": {"name": "kb_qa", "confidence": 0.8, "order_no": order_no},
                "order_no": order_no, "route": "kb", "route_history": ["intent"]}

    # LLM 增强路径（规则未命中时；无 key/超时/校验失败均静默降级）
    route, name, confidence = "fallback", "unknown", 0.3
    from smartsvc.infra import llm  # 延迟导入避免循环依赖

    if llm.llm_available():
        try:
            d = await llm.classify_intent(text)
        except Exception:  # noqa: BLE001 — LLM 异常绝不阻断主流程
            import logging

            logging.getLogger(__name__).exception("LLM intent classify failed, degrade to rules")
            d = None
        if d and d.get("confidence", 0) >= LLM_ROUTE_HYSTERESIS:
            mapped = INTENT_ROUTE_MAP.get(d["intent"])
            if mapped:
                route, name, confidence = mapped, d["intent"], d["confidence"]
                if d.get("order_no") and not order_no:
                    order_no = d["order_no"]

    intent = {"name": name, "confidence": confidence, "order_no": order_no}
    # order_no 必须写回顶层 State：子图 load_order_snapshot 用 state["order_no"]，
    # 仅放 intent 里不会进入 channels（D-30：chat 场景 KeyError 的根因）
    return {"intent": intent, "order_no": order_no, "route": route,
            "route_history": ["intent"]}


async def route_dispatch(state: ServiceState) -> dict:
    """校验预算并固化 route（03 §8.2）。"""
    return {"route": state.get("route", "fallback")}


def _need_more(state: ServiceState) -> str:
    missing = []
    if not state.get("order_no"):
        missing.append("订单号")
    if not state.get("as_type"):
        missing.append("售后类型")
    return "请补充：" + "、".join(missing) if missing else ""


async def _rag_answer(state: ServiceState) -> tuple[str, list[str]]:
    """RAG 问答（route=kb）：混合检索 → 引用组装 → LLM 生成 / 模板兜底。

    红线：引用只能来自检索结果；无命中/低相关 → 拒答并建议转人工，
    绝不编造企业政策。
    """
    text = state.get("user_input") or ""
    from smartsvc.infra.retriever import HybridRetriever

    d = await HybridRetriever().retrieve(text, top_k=3)
    hits = d.get("items") or []
    if not hits:
        return ("很抱歉，知识库中没有找到与您问题相关的内容。"
                "您可以补充细节，或输入「转人工」由人工客服为您解答。"), []
    top = hits[0]
    context = "\n\n".join(
        f"[{i + 1}] {h['title']}（{h['doc_no']}）：{h['snippet']}"
        for i, h in enumerate(hits))
    citations = [f"{h['doc_no']} {h['title']}" for h in hits]

    from smartsvc.infra import llm

    if llm.llm_available():
        raw = await llm.chat([
            {"role": "system",
             "content": "你是电商客服助手。仅依据下方知识库片段回答用户问题，"
                        "不得编造政策；片段不足以回答时明确说明并建议转人工。\n"
                        "知识库片段：\n" + context},
            {"role": "user", "content": text},
        ])
        if raw:
            return raw, citations
    # 无 LLM：模板回答（引用原文片段，不编造）
    body = "\n".join(f"· [{h['doc_no']}] {h['snippet']}" for h in hits[:2])
    return (f"根据知识库（《{top['title']}》）为您找到以下信息：\n{body}\n"
            "如需进一步帮助请输入「转人工」。"), citations


async def response(state: ServiceState) -> dict:
    # RAG 问答分支（route=kb）
    if state.get("route") == "kb":
        answer, citations = await _rag_answer(state)
        return {"final_answer": answer, "citations": citations}
    # 转人工话术（工单创建由 chat 层完成并回写 ticket_no）
    if state.get("route") == "human":
        ticket_no = state.get("ticket_no") or ""
        text = ("已为您转接人工客服。"
                + (f"工单号 {ticket_no}，" if ticket_no else "")
                + "客服会尽快与您联系，本会话期间 AI 将暂停自动回复。")
        return {"final_answer": text}
    decision = state.get("decision") or {}
    approval = state.get("approval") or {}
    ops = state.get("executed_ops") or []

    if decision.get("result") == "reject":
        reasons = "、".join(decision.get("reason_codes") or [])
        text = f"很抱歉，本次申请不符合售后条件（{reasons}）。{decision.get('note') or ''}"
    elif approval.get("status") == "rejected":
        text = "审批未通过，如需继续请补充凭证后重新申请。"
    elif any(op.get("op") == "refund" and op.get("status") == "success" for op in ops):
        text = (f"已为您完成退款 ¥{decision.get('amount')}，"
                f"退款单号 {state.get('request_no')}，预计 1-3 个工作日到账。")
    elif decision.get("needs_approval"):
        text = (f"申请已提交，金额 ¥{decision.get('amount')} 需人工审批"
                f"（{'一级' if decision.get('tier') == 1 else '二级'}），"
                f"单号 {state.get('request_no')}，审批后会自动执行。")
    else:
        extra = _need_more(state)
        text = extra or "您的请求已收到，但暂时无法自动处理，已转人工。"
    return {"final_answer": text}


async def fallback(state: ServiceState) -> dict:
    if state.get("final_answer"):
        return {}
    return {"final_answer": ("这个流程暂时无法自动完成，已为您转接人工客服。"
                            "您也可以直接提供订单号并说明售后诉求。")}
