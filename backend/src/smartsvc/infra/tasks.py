"""轻量后台任务体系（优化轮）：退款对账 + 幂等过期清理。

设计取舍（任务书第九阶段）：不引入 Celery/Redis 队列——当前任务量为单实例低频
（对账几十条/分钟、清理小时级），进程内 asyncio 周期任务即可满足：
- 任务周期在 lifespan 中启动（多 worker 时每个 worker 独立运行，任务均为幂等只读/收敛型，
  天然并发安全：reconcile 以 DB 状态为准、清理按条件删除，重复执行无副作用）。
- 禁用开关：SVC_BG_TASKS=0 关闭（测试环境避免干扰）。
- 失败不逃逸：每轮 try/except 全包，异常记日志下一轮继续。
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from smartsvc.infra.db.session import session_scope
from smartsvc.models import IdempotencyKey, RefundTransaction

logger = logging.getLogger(__name__)

REFUND_INTERVAL_SECONDS = 60
CLEANUP_INTERVAL_SECONDS = 3600
IDEMPOTENCY_TTL_HOURS = 72


async def reconcile_unknown_refunds() -> int:
    """对账：UNKNOWN 退款向网关查询并收敛状态（03 §13.4）。"""
    n = 0
    async with session_scope() as s:
        rows = (await s.execute(
            select(RefundTransaction).where(RefundTransaction.status == "unknown")
            .limit(50))).scalars().all()
        if not rows:
            return 0
        from smartsvc.domain.refund.gateway import get_gateway  # 延迟导入避免循环依赖

        gw = get_gateway()
        for rt in rows:
            result = await gw.query_refund(idem_key=rt.idem_key)
            if result.outcome.value == "success":
                rt.status = "success"
                rt.gateway_refund_no = result.gateway_refund_no
                n += 1
                logger.info("对账收敛: refund %s -> success (%s)",
                            rt.refund_no, result.gateway_refund_no)
            # FAILED 保持 unknown：可能网关侧尚未落地，下一轮继续查；
            # 连续多轮 FAILED 的升级为人工处理（当前记录日志，人工入口见 retry-execute）
    if n:
        logger.info("本轮对账收敛 %s 笔 unknown 退款", n)
    return n


async def cleanup_expired_idempotency() -> int:
    """清理过期幂等键（防表膨胀；键的状态语义已由业务表承载）。"""
    cutoff = datetime.now(UTC) - timedelta(hours=IDEMPOTENCY_TTL_HOURS)
    async with session_scope() as s:
        res = await s.execute(delete(IdempotencyKey).where(IdempotencyKey.created_at < cutoff))
        return res.rowcount or 0


SLA_INTERVAL_SECONDS = 300


async def sla_sweep() -> int:
    """SLA 扫描：对已超时未关闭工单写审计事件（job 类型；幂等：重复扫描只追加日志）。

    通知渠道（邮件/站内信）待接入；当前以审计+日志为准（可在告警平台基于
    AuditLog action=sla.overdue 建告警规则）。
    """
    from smartsvc.models import AuditLog, SupportTicket

    now = datetime.now(UTC)
    n = 0
    async with session_scope() as s:
        rows = (await s.execute(
            select(SupportTicket).where(
                SupportTicket.sla_due_at.is_not(None),
                SupportTicket.status.in_(("new", "assigned", "in_progress",
                                          "waiting_customer", "waiting_internal"))))).scalars().all()
        for t in rows:
            due = t.sla_due_at if t.sla_due_at.tzinfo else t.sla_due_at.replace(tzinfo=UTC)
            if due < now:
                s.add(AuditLog(actor_type="job", action="sla.overdue",
                               resource_type="support_ticket", resource_id=t.ticket_no,
                               after={"priority": t.priority,
                                      "overdue_minutes": int((now - due).total_seconds() / 60)},
                               result="failure"))
                n += 1
    if n:
        logger.warning("SLA 超时工单 %s 张（audit action=sla.overdue）", n)
    return n


async def _periodic(name: str, interval: int, fn) -> None:
    while True:
        try:
            await fn()
        except Exception:  # noqa: BLE001
            logger.exception("后台任务 %s 执行失败（下一轮继续）", name)
        await asyncio.sleep(interval)


async def start_background_tasks() -> list[asyncio.Task]:
    """lifespan 启动时调用；SVC_BG_TASKS=0 禁用（默认开）。"""
    if os.environ.get("SVC_BG_TASKS", "1") == "0":
        logger.info("后台任务已通过 SVC_BG_TASKS=0 禁用")
        return []
    logger.info("启动后台任务: reconcile(%ss) / cleanup(%ss)",
                REFUND_INTERVAL_SECONDS, CLEANUP_INTERVAL_SECONDS)
    return [
        asyncio.create_task(_periodic("refund_reconcile",
                                      REFUND_INTERVAL_SECONDS, reconcile_unknown_refunds)),
        asyncio.create_task(_periodic("idempotency_cleanup",
                                      CLEANUP_INTERVAL_SECONDS, cleanup_expired_idempotency)),
        asyncio.create_task(_periodic("sla_sweep",
                                      SLA_INTERVAL_SECONDS, sla_sweep)),
    ]


async def stop_background_tasks(tasks: list[asyncio.Task]) -> None:
    for t in tasks:
        t.cancel()
    for t in tasks:
        try:
            await t
        except asyncio.CancelledError:
            pass


