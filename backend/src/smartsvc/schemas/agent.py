from pydantic import BaseModel, Field


class RunIn(BaseModel):
    message: str = Field(default="", max_length=500)
    order_no: str = ""
    type: str = "refund_only"
    reason_code: str = "no_reason"
    scope: str = "item"
    quantity: int = 1
    order_item_id: int | None = None
    conversation_id: str | None = None


