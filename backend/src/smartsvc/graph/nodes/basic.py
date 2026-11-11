"""主图基础节点：bootstrap / intent_router / route_dispatch / response / fallback。"""
from __future__ import annotations

import re

from smartsvc.config import get_settings
from smartsvc.graph.state import ServiceState

ORDER_NO_RE = re.compile(r"ORD\d{10,20}")
AFTERSALES_KW = ("退", "换", "修", "坏", "不对", "退款", "退货", "售后")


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

    if hit and order_no:
        intent = {"name": "aftersales_request", "confidence": 0.9, "order_no": order_no}
        return {"intent": intent, "order_no": order_no, "route": "aftersales",
                "route_history": ["intent"]}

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


async def response(state: ServiceState) -> dict:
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
