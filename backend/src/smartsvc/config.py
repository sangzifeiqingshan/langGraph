"""应用配置（pydantic-settings）。

_config 真相源规则（05 §7.2）：
- 连接、开关、超时 → 本文件（环境变量）；
- 业务阈值 → rule_configs 表，本文件不定义阈值字段。
"""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SVC_", env_file=".env", extra="ignore")

    env: Literal["dev", "test", "staging", "prod"] = "dev"
    app_name: str = "Enterprise SmartService"
    api_prefix: str = "/api/v1"

    # --- 存储 ---
    database_dsn: str = "sqlite+aiosqlite:///./smartsvc.db"
    checkpoint_dsn: str = ""          # 为空则使用内存 Checkpointer（dev/test）
    redis_dsn: str = "redis://localhost:6379/0"
    milvus_uri: str = "http://localhost:19530"
    vector_backend: Literal["memory", "milvus"] = "memory"

    # --- 安全 ---
    jwt_secret: str = "dev-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_access_ttl_seconds: int = 1800
    jwt_refresh_ttl_seconds: int = 604800
    internal_token: str = "dev-internal-token"

    # --- LLM（未配置时走模板降级） ---
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model_router: str = "gpt-4o-mini"
    llm_model_answer: str = "gpt-4o"
    llm_timeout_seconds: float = 20.0

    # --- 运行时预算（03 §9.3） ---
    max_steps: int = 30
    recursion_limit: int = 60
    max_tool_calls: int = 8
    node_timeout_seconds: float = 10.0
    thread_lock_timeout_seconds: float = 5.0

    # --- 外部网关（默认 Mock） ---
    payment_gateway: Literal["mock", "real"] = "mock"
    mock_gateway_latency_ms: int = 60
    mock_gateway_failure_rate: Decimal = Decimal("0")

    # --- 可观测 ---
    seed_demo: bool = False            # 单机演示用：启动时灌演示数据
    db_pool_size: int = 10             # 连接池常驻连接（每进程）
    db_max_overflow: int = 10          # 连接池最大溢出（每进程）
    log_level: str = "INFO"
    log_json: bool = True

    @model_validator(mode="after")
    def _validate_prod_secrets(self) -> Settings:
        """生产红线（05 §16）：密钥必须显式配置，禁止 mock 支付网关。"""
        if self.env != "prod":
            return self
        weak_jwt = not self.jwt_secret or self.jwt_secret.startswith("dev-")
        if weak_jwt:
            raise ValueError("SVC_JWT_SECRET 在 prod 环境必须显式配置为强密钥")
        if not self.internal_token or self.internal_token.startswith("dev-"):
            raise ValueError("SVC_INTERNAL_TOKEN 在 prod 环境必须显式配置")
        if self.payment_gateway == "mock":
            raise ValueError("prod 环境禁止使用 mock 支付网关（SVC_PAYMENT_GATEWAY）")
        return self

    @property
    def is_sqlite(self) -> bool:
        return self.database_dsn.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
