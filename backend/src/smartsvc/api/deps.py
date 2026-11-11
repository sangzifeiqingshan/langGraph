"""FastAPI 依赖：会话、当前用户、权限校验。"""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from smartsvc.api.errors import AuthError, PermissionDenied
from smartsvc.constants import ROLE_PERMISSIONS
from smartsvc.infra.db.session import get_sessionmaker
from smartsvc.infra.security import TokenError, decode_token
from smartsvc.models import Role, User, UserRole


async def get_db() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as s:
        try:
            yield s
            await s.commit()
        except Exception:
            await s.rollback()
            raise


DbSession = Annotated[AsyncSession, Depends(get_db)]


async def get_current_user(
    db: DbSession, authorization: Annotated[str | None, Header()] = None,
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthError("缺少访问令牌")
    try:
        payload = decode_token(authorization.split(" ", 1)[1].strip())
    except TokenError as exc:
        # 错误信封面向最终用户：技术细节映射为可执行的用户话术（05 §10.2）
        user_msg = {
            "expired": "登录已过期，请重新登录",
        }.get(str(exc), "登录状态无效，请重新登录")
        raise AuthError(user_msg) from exc
    user = await db.get(User, int(payload["sub"]))
    if user is None or user.status != "active":
        raise AuthError("用户不可用")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def roles_of(db: AsyncSession, user: User) -> set[str]:
    rows = await db.execute(
        select(Role.code).join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id)
    )
    return {r for (r,) in rows.all()}


async def permissions_of(db: AsyncSession, user: User) -> set[str]:
    perms: set[str] = set()
    for role in await roles_of(db, user):
        perms |= set(ROLE_PERMISSIONS.get(role, frozenset()))
    return perms


def require_perm(perm: str):
    async def _checker(db: DbSession, user: CurrentUser) -> User:
        if perm not in await permissions_of(db, user):
            raise PermissionDenied(f"缺少权限 {perm}")
        return user
    return _checker
