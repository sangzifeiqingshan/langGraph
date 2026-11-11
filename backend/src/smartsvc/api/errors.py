"""异常体系与统一错误信封（05 §10）。"""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from smartsvc.domain.aftersales.service import AfterSalesError
from smartsvc.domain.aftersales.state_machine import IllegalStateTransition
from smartsvc.domain.approval.service import (
    ApprovalConflict,
    ApprovalNotFound,
    SelfApprovalForbidden,
)
from smartsvc.domain.idempotency.service import OperationInProgress
from smartsvc.domain.refund.service import RefundError
from smartsvc.infra.db.session import ThreadBusy
from smartsvc.infra.security import TokenError


class AppError(Exception):
    code = "INTERNAL_ERROR"
    http_status = 500
    user_message = "系统繁忙，请稍后重试"
    retryable = False

    def __init__(self, message: str | None = None):
        super().__init__(message or self.user_message)
        self.message = message or self.user_message


class ValidationError(AppError):
    code, http_status, user_message = "INVALID_ARGS", 422, "参数不合法"


class AuthError(AppError):
    code, http_status, user_message = "UNAUTHORIZED", 401, "请先登录"


class PermissionDenied(AppError):
    code, http_status, user_message = "FORBIDDEN", 403, "无权操作"


class NotFoundError(AppError):
    code, http_status, user_message = "NOT_FOUND", 404, "资源不存在"


class ConflictError(AppError):
    code, http_status, user_message = "CONFLICT", 409, "操作冲突"


class SessionBusy(AppError):
    code, http_status, user_message = "SESSION_BUSY", 409, "会话正在处理中，请稍候"


def envelope(code: str, message: str, trace_id: str | None, retryable: bool = False,
             details: object = None) -> dict:
    return {"error": {"code": code, "message": message, "trace_id": trace_id,
                      "retryable": retryable, "details": details}}


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):  # noqa: ANN202
        rid = getattr(request.state, "trace_id", None)
        return JSONResponse(status_code=exc.http_status,
                            content=envelope(exc.code, exc.message, rid, exc.retryable))

    @app.exception_handler(AfterSalesError)
    async def _as_error(request: Request, exc: AfterSalesError):  # noqa: ANN202
        rid = getattr(request.state, "trace_id", None)
        return JSONResponse(status_code=exc.http_status,
                            content=envelope(exc.code, exc.message or "售后操作失败", rid))

    @app.exception_handler(IllegalStateTransition)
    async def _state_error(request: Request, exc: IllegalStateTransition):  # noqa: ANN202
        rid = getattr(request.state, "trace_id", None)
        return JSONResponse(status_code=409,
                            content=envelope("ILLEGAL_STATE",
                                             f"非法状态转移: {exc.current} -> {exc.target}", rid))

    @app.exception_handler(OperationInProgress)
    async def _busy(request: Request, exc: OperationInProgress):  # noqa: ANN202
        rid = getattr(request.state, "trace_id", None)
        return JSONResponse(status_code=409,
                            content=envelope("OPERATION_IN_PROGRESS", "操作正在处理中", rid, True))

    @app.exception_handler(ThreadBusy)
    async def _thread_busy(request: Request, exc: ThreadBusy):  # noqa: ANN202
        rid = getattr(request.state, "trace_id", None)
        return JSONResponse(status_code=409,
                            content=envelope("SESSION_BUSY", "会话正在处理中，请稍候", rid, True))

    _TOKEN_MSG = {
        "expired": "登录已过期，请重新登录",
        "bad signature": "登录状态无效，请重新登录",
        "wrong token type": "登录状态无效，请重新登录",
        "malformed": "登录状态无效，请重新登录",
    }

    @app.exception_handler(TokenError)
    async def _token(request: Request, exc: TokenError):  # noqa: ANN202
        rid = getattr(request.state, "trace_id", None)
        msg = next((v for k, v in _TOKEN_MSG.items() if k in str(exc)), "登录状态无效，请重新登录")
        return JSONResponse(status_code=401, content=envelope("UNAUTHORIZED", msg, rid))

    @app.exception_handler(RefundError)
    async def _refund(request: Request, exc: RefundError):  # noqa: ANN202
        rid = getattr(request.state, "trace_id", None)
        status = 409 if exc.code in ("ILLEGAL_STATE_TRANSITION",) else 400
        return JSONResponse(status_code=status,
                            content=envelope(exc.code, str(exc), rid))

    @app.exception_handler(ApprovalConflict)
    async def _ap_conflict(request: Request, exc: ApprovalConflict):  # noqa: ANN202
        rid = getattr(request.state, "trace_id", None)
        msg = str(exc)
        user_msg = "该审批已处理，请刷新后重试" if "ALREADY_DECIDED" in msg else msg
        return JSONResponse(status_code=409, content=envelope("CONFLICT", user_msg, rid))

    @app.exception_handler(ApprovalNotFound)
    async def _ap_missing(request: Request, exc: ApprovalNotFound):  # noqa: ANN202
        rid = getattr(request.state, "trace_id", None)
        return JSONResponse(status_code=404, content=envelope("NOT_FOUND", "审批记录不存在", rid))

    @app.exception_handler(SelfApprovalForbidden)
    async def _ap_self(request: Request, exc: SelfApprovalForbidden):  # noqa: ANN202
        rid = getattr(request.state, "trace_id", None)
        return JSONResponse(status_code=403,
                            content=envelope("FORBIDDEN", "不可审批自己发起的申请", rid))
