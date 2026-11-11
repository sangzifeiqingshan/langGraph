import asyncio
import pathlib
import sys
import uuid

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE_DIR = pathlib.Path("D:/software/langGraph")


async def boot_server():
    """后台起 uvicorn，返回进程句柄。"""
    import os

    proc = await asyncio.create_subprocess_exec(
        str(BASE_DIR / "backend/.venv/Scripts/python.exe"), "-m", "uvicorn",
        "smartsvc.main:app", "--port", "8100",
        cwd=str(BASE_DIR / "backend"),
        env={**os.environ, "SVC_ENV": "dev",
             "SVC_DATABASE_DSN": "sqlite+aiosqlite:///./smartsvc.db",
             "SVC_FRONTEND_DIR": str(BASE_DIR / "frontend")},
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    await asyncio.sleep(10)
    return proc


async def main():
    proc = await boot_server()
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page(viewport={"width": 1440, "height": 900})
            js_errors = []
            page.on("pageerror", lambda e: js_errors.append(str(e)))
            await page.goto("http://localhost:8100/app/", wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)
            await page.screenshot(path=str(BASE_DIR / "docs/development/ui-console-1-boot.png"))

            # supervisor 登录
            await page.fill("#phone", "13800000002")
            await page.fill("#password", "Passw0rd!")
            await page.click("#btnLogin")
            await page.wait_for_timeout(1500)

            # 订单查询
            await page.click("#btnOrder")
            await page.wait_for_timeout(900)

            # 售后申请（860 → manual tier1）
            await page.click("#btnAS")
            await page.wait_for_timeout(1500)

            # 审批列表 + SSE 对话
            await page.click("#btnRefresh")
            await page.wait_for_timeout(800)
            await page.fill("#msg", "我的订单 ORD20261101000001 到哪了")
            await page.click("#btnSend")
            await page.wait_for_timeout(4500)
            await page.screenshot(path=str(BASE_DIR / "docs/development/ui-console-2-flow.png"))

            # 断言：终端里有命令回放与 JSON
            body = await page.inner_text("#term")
            checks = {
                "cmd 回放": "> login 13800000002" in body,
                "get-order": "> get-order ORD20261101000001" in body,
                "json 输出": '"order_no"' in body,
                "create-request": "> create-request ORD20261101000001" in body,
                "SSE 流式": "当前状态：delivered" in body or "delivered" in body,
                "无 pageerror": not js_errors,
            }
            print("UI 断言:")
            for k, v in checks.items():
                print(" ", "✓" if v else "✗", k)
            print("js_errors:", js_errors[:3] if js_errors else "无")
            await browser.close()
    finally:
        proc.terminate()


if __name__ == "__main__":
    asyncio.run(main())
