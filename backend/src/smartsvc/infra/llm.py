"""统一 LLM 调用抽象（优化轮第二阶段）。

设计：
- OpenAI 兼容 Chat Completions API（httpx 直接调用，不引入 langchain/openai SDK）。
- 配置驱动：SVC_LLM_BASE_URL / SVC_LLM_API_KEY / SVC_LLM_MODEL（config.py 已有前两者）。
- 结构化意图识别：JSON Schema 校验，失败进入安全降级（规则路由）。
- **安全红线**：LLM 只产出意图分类与话术，金额/审批/状态机全部由后端业务层决定。
- 无 key 时 available() 为 False，调用方走规则降级（不抛异常）。
- 真实供应商联调 NOT_EXECUTED（无外部 key）；单元测试用 httpx MockTransport。
"""
from __future__ import annotations

import json
import logging

import httpx

from smartsvc.config import get_settings

logger = logging.getLogger(__name__)

INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"enum": ["order_query", "logistics_query", "aftersales_request",
                            "refund_inquiry", "approval_inquiry", "kb_qa",
                            "chitchat", "unknown"]},
        "order_no": {"type": "string"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "required": ["intent"],
}

SYSTEM_PROMPT = (
    "你是电商客服系统的意图识别模块。只输出 JSON，"
    "字段：intent(order_query/logistics_query/aftersales_request/refund_inquiry/"
    "approval_inquiry/kb_qa/chitchat/unknown), order_no(如有), confidence(0-1)。"
    "不要输出任何其他内容。"
)


def llm_available() -> bool:
    s = get_settings()
    return bool(s.llm_api_key and s.llm_base_url)


async def chat(messages: list[dict], *, temperature: float = 0.2,
               max_tokens: int = 300,
               timeout: float = 8.0,  # noqa: ASYNC109 — 明确语义的 API 参数，非 Timeout 对象
               transport: httpx.AsyncBaseTransport | None = None) -> str | None:
    """调用 OpenAI 兼容 chat/completions；失败返回 None（调用方降级）。"""
    s = get_settings()
    if not (s.llm_api_key and s.llm_base_url):
        return None
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
            r = await client.post(
                s.llm_base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": "Bearer " + s.llm_api_key},
                json={"model": s.llm_model_router, "messages": messages,
                      "temperature": temperature, "max_tokens": max_tokens},
            )
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
    except Exception:  # noqa: BLE001
        logger.exception("LLM 调用失败（调用方应降级为规则路径）")
        return None


async def classify_intent(user_input: str,
                          transport: httpx.AsyncBaseTransport | None = None) -> dict | None:
    """结构化意图识别；任何失败返回 None（调用方降级规则路由）。"""
    raw = await chat([
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_input},
    ], transport=transport)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("LLM 意图输出非 JSON，降级")
        return None
    if not isinstance(data, dict) or "intent" not in data:
        return None
    if data["intent"] not in INTENT_SCHEMA["properties"]["intent"]["enum"]:
        return None
    data.setdefault("confidence", 0.5)
    data.setdefault("order_no", "")
    return data
