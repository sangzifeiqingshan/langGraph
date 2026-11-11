"""Phase 1: apply aftersales (needs approval) -> interrupt via PG checkpoint.
Self-contained (no local module imports)."""
import asyncio
import json
import sys
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
B = "http://127.0.0.1:8100/api/v1"


def req(path, data=None, tok=None):
    h = {"Content-Type": "application/json"}
    if tok:
        h["Authorization"] = "Bearer " + tok
    r = urllib.request.Request(B + path, method="POST" if data is not None else "GET",
                               data=json.dumps(data).encode() if data is not None else None,
                               headers=h)
    try:
        return json.loads(urllib.request.urlopen(r, timeout=60).read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def login(phone):
    return req("/auth/login", {"phone": phone, "password": "Passw0rd!"})["access_token"]


async def main():
    cust = login("13800000001")
    import uuid
    conv_id = ("rt-" + uuid.uuid4().hex[:8] + "-0000-0000-000000000000")[:36]

    old = req("/aftersales?limit=50", tok=cust)
    for it in old.get("items", []):
        if it["status"] in ("pending_review", "approved"):
            c = req(f"/aftersales/{it['request_no']}/cancel",
                    {"reason": "recovery test cleanup"}, tok=cust)
            print("old cancelled:", it["request_no"], c.get("status"))

    body = {"order_no": "ORD20261101000001", "type": "refund_only",
            "reason_code": "no_reason", "scope": "item", "quantity": 1,
            "order_item_id": 1, "conversation_id": conv_id}
    r = req("/agent/aftersales", body, tok=cust)
    print("step1 apply:", r["status"], "request:", r["request_no"],
          "approval:", r["approval_id"], "checkpointer:", r["checkpointer"])
    assert r["status"] == "interrupted" and r["checkpointer"] == "postgres", r

    with open("D:/software/langGraph/backend/.rt-state.json", "w", encoding="utf-8") as f:
        json.dump({"thread_id": r["thread_id"], "approval_id": r["approval_id"],
                   "request_no": r["request_no"], "conversation_id": conv_id}, f)
    print("state saved. now RESTART the service, then run resume script")


if __name__ == "__main__":
    asyncio.run(main())
