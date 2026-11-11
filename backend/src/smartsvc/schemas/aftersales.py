from typing import Literal

from pydantic import BaseModel, Field


class CreateIn(BaseModel):
    order_no: str
    type: Literal["refund_only", "return_refund", "exchange", "repair"] = "refund_only"
    reason_code: Literal["quality", "no_reason", "not_received", "wrong_item", "damaged",
                         "misshipped"] = "no_reason"
    scope: Literal["order", "item"] = "item"
    quantity: int = Field(default=0, ge=0, le=99)
    order_item_id: int | None = None
    responsibility: Literal["buyer", "merchant"] = "buyer"
    is_quality_issue: bool = False
    shipping_insurance: bool = False
    conversation_id: str = "console"
    client_msg_id: str | None = None



class CreateOut(BaseModel):
    request_no: str | None
    execution: dict | None = None   # 自动通过路径的退款执行结果
    status: str | None
    result: str
    amount: str
    tier: int
    reason_codes: list[str]
    notes: list[str]
    approval_id: int | None = None
    requires_intercept: bool = False


