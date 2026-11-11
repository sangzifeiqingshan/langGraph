"""认证接口。"""
from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from smartsvc.api.deps import CurrentUser, DbSession, permissions_of, roles_of
from smartsvc.api.errors import AuthError
from smartsvc.config import get_settings
from smartsvc.infra.security import create_token, verify_password
from smartsvc.models import User
from smartsvc.schemas.auth import LoginIn, TokenOut

router = APIRouter(prefix="/auth", tags=["auth"])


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
