"""JWT（HS256，标准库实现，避免额外依赖）与密码哈希。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from typing import Any

from smartsvc.config import get_settings

PBKDF2_ITER = 120_000


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str) -> str:
    salt = uuid.uuid4().hex
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PBKDF2_ITER)
    return f"pbkdf2${PBKDF2_ITER}${salt}${dk.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        _, iters, salt, digest = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iters))
        return hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


def create_token(*, user_id: int, role: str, ttl: int | None = None, typ: str = "access") -> str:
    s = get_settings()
    now = int(time.time())
    payload = {
        "sub": str(user_id), "role": role, "typ": typ, "iat": now,
        "exp": now + (ttl if ttl is not None else s.jwt_access_ttl_seconds),
        "jti": uuid.uuid4().hex,
    }
    header = {"alg": "HS256", "typ": "JWT"}
    seg = f"{_b64e(json.dumps(header, separators=(',', ':')).encode())}." \
          f"{_b64e(json.dumps(payload, separators=(',', ':')).encode())}"
    sig = hmac.new(s.jwt_secret.encode(), seg.encode(), hashlib.sha256).digest()
    return f"{seg}.{_b64e(sig)}"


class TokenError(Exception):
    pass


def decode_token(token: str, *, expect: str = "access") -> dict[str, Any]:
    s = get_settings()
    try:
        head, body, sig = token.split(".")
    except ValueError as exc:
        raise TokenError("malformed") from exc
    expect_sig = _b64e(hmac.new(s.jwt_secret.encode(), f"{head}.{body}".encode(),
                               hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expect_sig):
        raise TokenError("bad signature")
    payload = json.loads(_b64d(body))
    if payload.get("typ") != expect:
        raise TokenError("wrong token type")
    if int(payload.get("exp", 0)) < int(time.time()):
        raise TokenError("expired")
    return payload
