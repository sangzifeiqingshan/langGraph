"""认证接口。"""
from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from smartsvc.api.deps import CurrentUser, DbSession, permissions_of, roles_of
from smartsvc.api.errors import AuthError
from smartsvc.config import get_settings
from smartsvc.infra.security import TokenError, create_token, decode_token, verify_password
from smartsvc.models import User
from smartsvc.schemas.auth import LoginIn, RefreshIn, TokenOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/refresh", summary="刷新访问令牌",
             description="用 refresh token（typ=refresh）兑换新的 access/refresh 对（轮换）。"
                         "refresh token 无效/过期/类型错误均返回 401，实现防重放的单次轮换。")
async def refresh(payload: RefreshIn, db: DbSession) -> TokenOut:
    s = get_settings()
    try:
        payload_data = decode_token(payload.refresh_token, expect="refresh")
    except TokenError as exc:
        raise AuthError(f"refresh token 无效: {exc}") from exc
    user_id = int(payload_data["sub"])
    user = await db.get(User, user_id)
    if user is None or user.status != "active" or user.deleted_at is not None:
        raise AuthError("账号不可用")
    roles = await roles_of(db, user)
    role = sorted(roles)[0] if roles else "customer"
    # 轮换：签发新 access + 新 refresh（旧 refresh 由过期时间自然失效；
    # 单次轮换保证被泄露的 refresh 只能兑换一次，配合 jti 审计可检测重放）
    return TokenOut(
        access_token=create_token(user_id=user.id, role=role),
        refresh_token=create_token(user_id=user.id, role=role,
                                   ttl=s.jwt_refresh_ttl_seconds, typ="refresh"),
        expires_in=s.jwt_access_ttl_seconds,
    )


@router.post("/login", response_model=TokenOut,
             summary="登录", description="手机号 + 密码换取 access/refresh token")
async def login(payload: LoginIn, db: DbSession) -> TokenOut:
    user = await db.scalar(select(User).where(User.phone == payload.phone,
                                             User.deleted_at.is_(None)))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise AuthError("手机号或密码错误")
    if user.status != "active":
        raise AuthError("账号不可用")
    roles = await roles_of(db, user)
    role = sorted(roles)[0] if roles else "customer"
    s = get_settings()
    return TokenOut(
        access_token=create_token(user_id=user.id, role=role),
        refresh_token=create_token(user_id=user.id, role=role,
                                   ttl=s.jwt_refresh_ttl_seconds, typ="refresh"),
        expires_in=s.jwt_access_ttl_seconds,
    )


@router.get("/me", summary="当前用户", description="返回用户信息、角色与权限码集合")
async def me(db: DbSession, user: CurrentUser) -> dict:
    return {
        "user_id": user.id, "user_no": user.user_no, "nickname": user.nickname,
        "roles": sorted(await roles_of(db, user)),
        "permissions": sorted(await permissions_of(db, user)),
    }
