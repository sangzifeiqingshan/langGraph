"""管理接口：执行轨迹、审计、规则配置。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select

from smartsvc.api.deps import DbSession, require_perm
from smartsvc.constants import PERM_AUDIT_READ, PERM_RULE_MANAGE
from smartsvc.models import AgentRun, AuditLog, RuleConfig, ToolCall
from smartsvc.schemas.admin import RuleIn

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/runs/{run_id}", summary="执行轨迹",
             description="按 run_id 查 Agent 运行状态、步数与工具调用明细（需 audit:read）")
async def get_run(run_id: str, db: DbSession,
                  _=Depends(require_perm(PERM_AUDIT_READ))) -> dict:
    run = await db.scalar(select(AgentRun).where(AgentRun.run_id == run_id))
    if run is None:
        return {"run_id": run_id, "found": False}
    calls = (await db.execute(select(ToolCall).where(ToolCall.run_id == run_id)
                              .order_by(ToolCall.id))).scalars().all()
    return {"run_id": run.run_id, "status": run.status, "route": run.route,
            "step_count": run.step_count, "steps": run.steps,
            "tool_calls": [{"tool": c.tool_name, "status": c.status,
                            "latency_ms": c.latency_ms, "idempotent_hit": c.idempotent_hit}
                           for c in calls]}


@router.get("/audit", summary="审计日志",
             description="倒序返回最近审计记录（需 audit:read）")
async def audit(db: DbSession, limit: int = 50,
                _=Depends(require_perm(PERM_AUDIT_READ))) -> dict:
    rows = (await db.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))
            ).scalars().all()
    return {"items": [{"action": a.action, "resource": f"{a.resource_type}:{a.resource_id}",
                       "result": a.result, "at": a.created_at.isoformat()} for a in rows]}


@router.get("/rules", summary="规则配置列表",
             description="列出生效中的业务阈值配置（需 rule:manage）")
async def list_rules(db: DbSession, _=Depends(require_perm(PERM_RULE_MANAGE))) -> dict:
    rows = (await db.execute(select(RuleConfig).where(RuleConfig.status == "active"))).scalars()
    return {"items": [{"rule_code": r.rule_code, "params": r.params} for r in rows]}


@router.put("/rules/{rule_code}", summary="更新规则配置",
             description="按 rule_code 新增或更新阈值；阈值唯一真相源是 rule_configs 表")
async def upsert_rule(rule_code: str, payload: RuleIn, db: DbSession,
                      _=Depends(require_perm(PERM_RULE_MANAGE))) -> dict:
    row = await db.scalar(select(RuleConfig).where(RuleConfig.rule_code == rule_code,
                                                  RuleConfig.status == "active"))
    if row is None:
        row = RuleConfig(rule_code=rule_code, params={"value": payload.value}, status="active")
        db.add(row)
    else:
        row.params = {"value": payload.value}
    await db.flush()
    return {"rule_code": rule_code, "params": row.params}
