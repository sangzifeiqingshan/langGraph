"""Phase 2 (run AFTER service restart): approve -> resume -> refund once."""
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
    state = json.load(open("D:/software/langGraph/backend/.rt-state.json", encoding="utf-8"))
    sup = login("13800000002")

    r = req(f"/approvals/{state['approval_id']}/decide",
            {"approve": True, "comment": "recovery test: approve after restart"}, tok=sup)
    print("step2 decide:", r.get("status"), "resumed:", r.get("resumed"),
          "execution:", json.dumps(r.get("execution", {})))
    assert r.get("resumed") is True, f"expected resumed via checkpoint, got {r}"
    assert r["execution"]["status"] == "success", r["execution"]

    r2 = req(f"/approvals/{state['approval_id']}/decide",
             {"approve": True, "comment": "duplicate consume attempt"}, tok=sup)
    code = r2.get("error", {}).get("code", "unexpected")
    print("step3 duplicate decide:", code, "(expect CONFLICT)")
    assert code == "CONFLICT", r2

    d = req(f"/aftersales/{state['request_no']}", tok=sup)
    print("final aftersales status:", d["status"])
    assert d["status"] == "refunded"
    print("RECOVERY OK: restart -> resume -> refund exactly once")


if __name__ == "__main__":
    asyncio.run(main())
