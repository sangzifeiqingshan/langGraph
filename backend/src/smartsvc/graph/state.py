"""图状态（03 §6.1 的落地版，仅保留已实现节点真正用到的字段）。"""
from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class ServiceState(TypedDict, total=False):
    # ① 标识（写入后不可变）
    thread_id: str
    run_id: str
    user_id: int
    user_role: str
    execution_identity: str          # user_session | system_approved

    # ② 输入
    user_input: str
    order_no: str
    as_type: str
    reason_code: str
    scope: str
    quantity: int
    order_item_id: int | None
    conversation_id: str

    # ③ 理解
    intent: dict[str, Any]
    route: str

    # ⑤ 业务快照
    order_snapshot: dict[str, Any] | None
    snapshot_version: int | None

    # ⑥ 售后与决策
    request_no: str | None
    request_id: int | None
    approval_id: int | None
    approval: dict[str, Any] | None
    decision: dict[str, Any] | None
    executed_ops: Annotated[list[dict], operator.add]

    # ⑦ 控制
    step_count: int
    route_history: Annotated[list[str], operator.add]
    errors: Annotated[list[dict], operator.add]

    # ⑧ 输出
    final_answer: str | None
    citations: list[str]
    ticket_no: str | None
    degraded: Annotated[list[str], operator.add]


def new_state(**kw: Any) -> ServiceState:
    base: ServiceState = {
        "step_count": 0, "route_history": [], "errors": [], "executed_ops": [],
        "degraded": [], "intent": {}, "order_snapshot": None, "approval": None,
        "citations": [], "ticket_no": None,
        "decision": None, "request_no": None, "request_id": None, "approval_id": None, "final_answer": None,
        "execution_identity": "user_session",
    }
    base.update(kw)  # type: ignore[typeddict-item]
    return base
