"""intent_router 的 LLM 增强路径测试（MockTransport，不依赖真实供应商）。"""
from __future__ import annotations

import httpx
import pytest

from smartsvc.config import get_settings
from smartsvc.graph.nodes import basic
from smartsvc.graph.state import new_state
from smartsvc.infra import llm


@pytest.fixture()
def llm_on(monkeypatch):
    monkeypatch.setenv("SVC_LLM_BASE_URL", "http://mock-llm/v1")
    monkeypatch.setenv("SVC_LLM_API_KEY", "test-key")
    get_settings.cache_clear()
    yield
    monkeypatch.delenv("SVC_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("SVC_LLM_API_KEY", raising=False)
    get_settings.cache_clear()


def _mock(handler):
    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_rule_wins_over_llm(llm_on, monkeypatch):
    """规则命中（关键词+订单号）时直接 aftersales，不调用 LLM。"""
    calls = []

    async def fake_classify(text, transport=None):
        calls.append(text)
        return {"intent": "unknown", "confidence": 0.9, "order_no": ""}

    monkeypatch.setattr(llm, "classify_intent", fake_classify)
    out = await basic.intent_router(
        new_state(user_input="我要给订单 ORD20261101000001 退款"))
    assert out["route"] == "aftersales"
    assert out["order_no"] == "ORD20261101000001"
    assert calls == []   # 规则命中 → LLM 未被调用


@pytest.mark.asyncio
async def test_llm_high_confidence_route(llm_on, monkeypatch):
    """规则未命中 + LLM 高置信度 → 采信 LLM 意图映射路由。"""
    async def fake_classify(text, transport=None):
        return {"intent": "order_query", "order_no": "", "confidence": 0.9}

    monkeypatch.setattr(llm, "classify_intent", fake_classify)
    out = await basic.intent_router(new_state(user_input="帮我看看那个包裹的状态"))
    assert out["route"] == "order"
    assert out["intent"]["name"] == "order_query"


@pytest.mark.asyncio
async def test_llm_low_confidence_falls_back(llm_on, monkeypatch):
    """LLM 低置信度 → 仍落 fallback。"""
    async def fake_classify(text, transport=None):
        return {"intent": "order_query", "confidence": 0.4, "order_no": ""}

    monkeypatch.setattr(llm, "classify_intent", fake_classify)
    out = await basic.intent_router(new_state(user_input="嗯那个东西怎么样"))
    assert out["route"] == "fallback"


@pytest.mark.asyncio
async def test_llm_failure_falls_back(llm_on, monkeypatch):
    """LLM 超时/异常 → 安全降级 fallback，不抛异常。"""
    async def fake_classify(text, transport=None):
        raise httpx.ConnectTimeout("mock")

    monkeypatch.setattr(llm, "classify_intent", fake_classify)
    out = await basic.intent_router(new_state(user_input="随便聊聊天气"))
    assert out["route"] == "fallback"


@pytest.mark.asyncio
async def test_llm_off_keeps_rule_behavior(monkeypatch):
    """无 LLM key：行为与改造前一致（规则未命中 → fallback）。"""
    monkeypatch.delenv("SVC_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("SVC_LLM_API_KEY", raising=False)
    get_settings.cache_clear()
    out = await basic.intent_router(new_state(user_input="随便聊聊天气"))
    assert out["route"] == "fallback"
    assert out["intent"]["confidence"] == 0.3
