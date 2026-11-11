"""前端浏览器端到端验证（Playwright + Chromium，真实 nginx + 后端 + PG）。

运行前置：docker compose up -d（服务栈 running），且演示订单无进行中的售后单。
"""
from __future__ import annotations

import json
import sys

from playwright.sync_api import sync_playwright

BASE = "http://localhost:18080"
ORDER_NO = "ORD20261101000001"
shots: list[str] = []
console_errors: list[str] = []


def shot(page, name):
    path = f"../docs/development/e2e-{name}.png"
    page.screenshot(path=path, full_page=False)
    shots.append(path)


def wait_contains(page, selector, needle, timeout=20000):
    page.wait_for_function(
        "([sel, needle]) => (document.querySelector(sel)?.textContent || '').includes(needle)",
        arg=[selector, needle], timeout=timeout,
    )


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))

        # ---- 1. 打开页面 ----
        page.goto(BASE, wait_until="domcontentloaded")
        assert page.locator("h1").inner_text().startswith("Enterprise SmartService")
        shot(page, "01-首页")
        print("PASS open page")

        # ---- 2. 登录（顾客）----
        page.fill("#phone", "13800000001")
        page.fill("#password", "Passw0rd!")
        page.click("#btnLogin")
        wait_contains(page, "#loginState", "已登录")
        wait_contains(page, "#meBox", "order:read:self")
        print("PASS login")
        shot(page, "02-登录")

        # ---- 3. 订单查询 ----
        page.click("#btnOrder")
        wait_contains(page, "#orderOut", "delivered")
        out = page.inner_text("#orderOut")
        assert ORDER_NO in out and "880.00" in out
        print("PASS order query")
        shot(page, "03-订单")

        # ---- 4. 申请售后（860 元；若此前已退款则剩余 20 元 → 自动通过）----
        page.select_option("#asType", "refund_only")
        page.select_option("#reason", "no_reason")
        page.fill("#itemId", "1")
        page.click("#btnAS")
        page.wait_for_function(
            "() => /manual|pass|reject|提交失败/.test(document.querySelector('#asOut').textContent)",
            timeout=20000)
        as_out = json.loads(page.inner_text("#asOut"))
        request_no = as_out.get("request_no")
        print("PASS aftersales create:", as_out["result"], as_out["amount"])

        # ---- 5. 顾客视角查详情 ----
        token = page.evaluate("localStorage.getItem('svc_token')")
        detail = page.evaluate(
            "async (args) => (await (await fetch('/api/v1/aftersales/' + args.request_no,"
            "{headers:{Authorization:'Bearer '+args.token}})).json())",
            {"request_no": request_no, "token": token},
        )
        assert detail["status"] in ("pending_review", "approved", "refunded"), detail

        # ---- 6. 需审批 → 主管审批 → 执行 ----
        if as_out["result"] == "manual":
            approval_id = as_out["approval_id"]
            assert approval_id
            sup = page.evaluate(
                "async () => (await (await fetch('/api/v1/auth/login',"
                "{method:'POST',headers:{'Content-Type':'application/json'},"
                "body:JSON.stringify({phone:'13800000002',password:'Passw0rd!'})})).json())"
            )
            page.evaluate(f"localStorage.setItem('svc_token', '{sup['access_token']}')")
            page.reload(wait_until="domcontentloaded")
            page.click("#btnRefresh")
            wait_contains(page, "#approvals", f"#{approval_id}")
            page.fill("#apId", str(approval_id))
            page.fill("#apComment", "浏览器端到端测试：同意退款")
            page.click("#btnApprove")
            wait_contains(page, "#apOut", '"status": "success"')
            ap_out = json.loads(page.inner_text("#apOut"))
            assert ap_out["execution"]["status"] == "success", ap_out
            print("PASS approve → execute → refund success")
            shot(page, "05-审批通过")

        # ---- 7. 确认 refunded ----
        cust = page.evaluate(
            "async () => (await (await fetch('/api/v1/auth/login',"
            "{method:'POST',headers:{'Content-Type':'application/json'},"
            "body:JSON.stringify({phone:'13800000001',password:'Passw0rd!'})})).json())"
        )
        page.evaluate(f"localStorage.setItem('svc_token', '{cust['access_token']}')")
        detail2 = page.evaluate(
            "async (tok) => (await (await fetch('/api/v1/aftersales/" + request_no + "',"
            "{headers:{Authorization:'Bearer '+tok}})).json())", cust["access_token"])
        assert detail2["status"] == "refunded", detail2
        print("PASS customer sees refunded", detail2["refunded_amount"])

        # ---- 8. SSE 对话（真实浏览器 fetch 流式）----
        page.fill("#msg", f"我的订单 {ORDER_NO} 到哪了")
        page.click("#btnSend")
        wait_contains(page, "#chat", "delivered", timeout=20000)
        chat_text = page.inner_text("#chat")
        assert ORDER_NO in chat_text
        print("PASS SSE chat streamed in real browser")
        shot(page, "06-SSE对话")

        real_errors = [e for e in console_errors if "403" not in e and "Failed to load resource" not in e]
        if real_errors:
            print("CONSOLE ERRORS:", real_errors[:5])

        browser.close()
        print(f"E2E OK | 截图 {len(shots)} 张 | 非预期 console 错误 {len(real_errors)} 个")
        return 0 if not real_errors else 1


if __name__ == "__main__":
    sys.exit(main())
