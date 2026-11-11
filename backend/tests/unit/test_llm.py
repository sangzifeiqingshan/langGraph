"""LLM 抽象层测试：MockTransport 模拟 OpenAI 兼容 API（真实供应商联调 NOT_EXECUTED）。"""
from __future__ import annotations

import json

import httpx
import pytest

from smartsvc.config import get_settings
from smartsvc.infra import llm


def _clear_settings_cache():
    get_settings.cache_clear()


@pytest.fixture()
def llm_env(monkeypatch):
    monkeypatch.setenv("SVC_LLM_BASE_URL", "http://mock-llm/v1")
    monkeypatch.setenv("SVC_LLM_API_KEY", "test-key-123")
    monkeypatch.setenv("SVC_LLM_MODEL_ROUTER", "gpt-4o-mini")
    _clear_settings_cache()


def _mock_transport(handler):
    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_llm_unavailable_without_key(monkeypatch):
    monkeypatch.delenv("SVC_LLM_API_KEY", raising=False)
    monkeypatch.delenv("SVC_LLM_BASE_URL", raising=False)
    _clear_settings_cache()
    assert llm.llm_available() is False
    assert await llm.classify_intent("退款") is None   # 安全降级：返回 None


@pytest.mark.asyncio
async def test_classify_intent_valid(llm_env):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["model"] == "gpt-4o-mini"
        assert body["messages"][0]["role"] == "system"
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(
            {"intent": "aftersales_request", "order_no": "ORD20261101000001",
             "confidence": 0.95})}}]})

    d = await llm.classify_intent("我要给订单 ORD20261101000001 退款",
                                  transport=_mock_transport(handler))
    assert d["intent"] == "aftersales_request"
    assert d["order_no"] == "ORD20261101000001"


@pytest.mark.asyncio
async def test_classify_intent_invalid_json_degrades(llm_env):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "这不是JSON"}}]})

    d = await llm.classify_intent("随便说点什么", transport=_mock_transport(handler))
    assert d is None   # 结构校验失败 → 安全降级


@pytest.mark.asyncio
async def test_classify_intent_illegal_intent_rejected(llm_env):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(
            {"intent": "root_database_drop"})}}]})   # 越权意图枚举外

    d = await llm.classify_intent("drop database", transport=_mock_transport(handler))
    assert d is None   # 枚举校验拒绝


@pytest.mark.asyncio
async def test_chat_timeout_degrades(llm_env):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("mock timeout")

    d = await llm.classify_intent("退款", transport=_mock_transport(handler))
    assert d is None   # 超时 → 降级为规则路径，不抛异常
