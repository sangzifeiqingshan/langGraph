"""全局常量：状态枚举、权限码、错误码、阈值默认值。

唯一来源原则（05 §7.2）：阈值以 rule_configs 表为准，此处仅放代码级默认与枚举。
任何地方都不得再写字符串字面量。
"""
from __future__ import annotations

from decimal import Decimal
from typing import Final

# ---------------- 订单状态（04 §8.2） ----------------
ORDER_STATUSES: Final = (
    "pending_pay", "paid", "shipped", "delivered", "completed", "cancelled", "closed",
)
ORDER_ACTIVE_FOR_AFTERSALES: Final = ("paid", "shipped", "delivered")

# ---------------- 售后状态（04 §8.1，12 个） ----------------
AS_PENDING_REVIEW = "pending_review"
AS_APPROVED = "approved"
AS_REJECTED = "rejected"
AS_CANCELLED = "cancelled"
AS_WAITING_INTERCEPT = "waiting_intercept"
AS_WAITING_RETURN = "waiting_return"
AS_WAITING_INSPECT = "waiting_inspect"
AS_REFUNDING = "refunding"
AS_REFUNDED = "refunded"
AS_EXECUTION_FAILED = "execution_failed"
AS_COMPLETED = "completed"
AS_CLOSED = "closed"

AFTERSALES_STATUSES: Final = (
    AS_PENDING_REVIEW, AS_APPROVED, AS_REJECTED, AS_CANCELLED, AS_WAITING_INTERCEPT,
    AS_WAITING_RETURN, AS_WAITING_INSPECT, AS_REFUNDING, AS_REFUNDED,
    AS_EXECUTION_FAILED, AS_COMPLETED, AS_CLOSED,
)

# BR-AS-011：活动状态集合（唯一来源）。必须与 04 §4.3 唯一索引谓词的补集严格一致，
# 即索引 WHERE status NOT IN NON_ACTIVE。
ACTIVE_AFTERSALES_STATUS: Final = (
    AS_PENDING_REVIEW, AS_APPROVED, AS_WAITING_INTERCEPT, AS_WAITING_RETURN,
    AS_WAITING_INSPECT, AS_REFUNDING, AS_EXECUTION_FAILED,
)
NON_ACTIVE_AFTERSALES_STATUS: Final = (
    AS_REJECTED, AS_CANCELLED, AS_COMPLETED, AS_CLOSED, AS_REFUNDED,
)

# ---------------- 售后类型 ----------------
AS_TYPES: Final = ("refund_only", "return_refund", "exchange", "repair")

# ---------------- 原因码（01 §8.1 / 03 §19） ----------------
RC_QUALITY = "quality"
RC_NO_REASON = "no_reason"
RC_NOT_RECEIVED = "not_received"
RC_WRONG_ITEM = "wrong_item"
RC_DAMAGED = "damaged"
RC_MISSHIPPED = "misshipped"

# ---------------- 判定结果 ----------------
RESULT_PASS = "pass"
RESULT_REJECT = "reject"
RESULT_MANUAL = "manual"

# ---------------- 审批层级 ----------------
TIER_NONE = 0
TIER_1 = 1
TIER_2 = 2

# ---------------- 幂等状态（04 §4.7） ----------------
IDEM_PROCESSING = "processing"
IDEM_SUCCESS = "success"
IDEM_FAILED = "failed"
IDEM_UNKNOWN = "unknown"
IDEM_STALE = "stale"

# ---------------- 工单状态（04 §8.2） ----------------
TICKET_OPEN = "open"
TICKET_IN_PROGRESS = "in_progress"
TICKET_WAITING_APPROVAL = "waiting_approval"
TICKET_WAITING_RETURN = "waiting_return"
TICKET_WAITING_INSPECT = "waiting_inspect"
TICKET_WAITING_INTERCEPT = "waiting_intercept"
TICKET_EXECUTING = "executing"
TICKET_COMPLETED = "completed"
TICKET_CLOSED = "closed"

# ---------------- 明细售后冗余状态（04 §4.2） ----------------
ITEM_AS_NONE = "none"
ITEM_AS_APPLYING = "applying"
ITEM_AS_PROCESSING = "processing"
ITEM_AS_COMPLETED = "completed"
ITEM_AS_REJECTED = "rejected"

# ---------------- 操作者类型（04 §4.4） ----------------
OPERATOR_SYSTEM = "system"
OPERATOR_AGENT = "agent"
OPERATOR_APPROVER = "approver"
OPERATOR_JOB = "job"
OPERATOR_CUSTOMER = "customer"
OPERATOR_AI = "ai"

# ---------------- 客服工单（最终交付冲刺：独立于售后工单） ----------------
TK_NEW = "new"
TK_ASSIGNED = "assigned"
TK_IN_PROGRESS = "in_progress"
TK_WAITING_CUSTOMER = "waiting_customer"
TK_WAITING_INTERNAL = "waiting_internal"
TK_RESOLVED = "resolved"
TK_REOPENED = "reopened"
# TK_CLOSED 复用上方 closed

TK_PRIORITY_LOW = "low"
TK_PRIORITY_NORMAL = "normal"
TK_PRIORITY_HIGH = "high"
TK_PRIORITY_URGENT = "urgent"

# 合法状态流转表（服务端校验，前端不可绕过）
TK_TRANSITIONS: dict[str, set[str]] = {
    "new": {"assigned", "in_progress", "closed"},
    "assigned": {"in_progress", "waiting_customer", "waiting_internal", "closed"},
    "in_progress": {"waiting_customer", "waiting_internal", "resolved", "closed"},
    "waiting_customer": {"in_progress", "resolved", "closed"},
    "waiting_internal": {"in_progress", "resolved", "closed"},
    "resolved": {"closed", "reopened"},
    "reopened": {"in_progress", "closed"},
    "closed": {"reopened"},
}

TK_SLA_HOURS = {"urgent": 2, "high": 8, "normal": 24, "low": 72}   # 阈值集中配置

# ---------------- 退款流水状态 ----------------
REFUND_PROCESSING = "processing"
REFUND_SUCCESS = "success"
REFUND_FAILED = "failed"
REFUND_UNKNOWN = "unknown"

# ---------------- 执行身份（02 §10.2） ----------------
IDENTITY_USER = "user_session"
IDENTITY_AGENT = "agent_session"
IDENTITY_SYSTEM_APPROVED = "system_approved"

# ---------------- 权限码（01 §3.2） ----------------
PERM_CONVERSATION_CREATE = "conversation:create"
PERM_CONVERSATION_TAKEOVER = "conversation:takeover"
PERM_ORDER_READ_SELF = "order:read:self"
PERM_ORDER_READ_ANY = "order:read:any"
PERM_AS_CREATE_SELF = "aftersales:create:self"
PERM_AS_CREATE_PROXY = "aftersales:create:proxy"
PERM_AS_OVERRIDE = "aftersales:override_decision"
PERM_APPROVAL_T1 = "approval:decide:tier1"
PERM_APPROVAL_T2 = "approval:decide:tier2"
PERM_AS_RETRY_EXECUTE = "aftersales:retry_execute"
PERM_KB_MANAGE = "kb:manage"
PERM_PROMPT_MANAGE = "prompt:manage"
PERM_AUDIT_READ = "audit:read"
PERM_RULE_MANAGE = "rule:manage"

ROLE_PERMISSIONS: Final[dict[str, frozenset[str]]] = {
    "customer": frozenset({PERM_CONVERSATION_CREATE, PERM_ORDER_READ_SELF, PERM_AS_CREATE_SELF}),
    "agent": frozenset({
        PERM_CONVERSATION_CREATE, PERM_CONVERSATION_TAKEOVER, PERM_ORDER_READ_SELF,
        PERM_ORDER_READ_ANY, PERM_AS_CREATE_SELF, PERM_AS_CREATE_PROXY,
    }),
    "supervisor": frozenset({
        PERM_CONVERSATION_CREATE, PERM_CONVERSATION_TAKEOVER, PERM_ORDER_READ_SELF,
        PERM_ORDER_READ_ANY, PERM_AS_OVERRIDE, PERM_APPROVAL_T1, PERM_AUDIT_READ,
    }),
    "finance": frozenset({PERM_ORDER_READ_SELF, PERM_ORDER_READ_ANY, PERM_APPROVAL_T2, PERM_AUDIT_READ}),
    "admin": frozenset({
        PERM_ORDER_READ_SELF, PERM_ORDER_READ_ANY, PERM_AS_RETRY_EXECUTE,
        PERM_KB_MANAGE, PERM_PROMPT_MANAGE, PERM_AUDIT_READ, PERM_RULE_MANAGE,
    }),
}

# ---------------- 业务阈值默认值（运行时以 rule_configs 为准） ----------------
DEFAULT_RULE_PARAMS: Final[dict[str, Decimal | int]] = {
    "refund.auto_threshold": Decimal("500.00"),      # BR-AP-002
    "refund.tier2_threshold": Decimal("5000.00"),    # BR-AP-002
    "risk.manual_threshold": Decimal("0.6"),         # BR-AP-002
    "logistics.stale_hours": 72,                     # 物流异常判定
    "aftersales.return_window_hours": 168,           # 7 天无理由
    "aftersales.quality_window_hours": 360,          # 15 天质量问题
    "aftersales.repair_window_hours": 8760,          # 365 天维修
    "aftersales.intercept_timeout_hours": 2,         # 拦截等待上限
}

# ---------------- 运行预算（03 §9.3） ----------------
MAX_STEPS: Final = 30
RECURSION_LIMIT: Final = 60
MAX_TOOL_CALLS: Final = 8
MAX_SAME_ROUTE: Final = 3
MAX_REVALIDATE: Final = 2

# ---------------- 不可无理由退货的类目（BR-AS-004） ----------------
NO_REASON_RETURN_EXCLUDED_CATEGORIES: Final = frozenset({
    "custom", "fresh", "digital", "personal_care", "underwear",
})
