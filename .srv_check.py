import asyncio
import os
import sys
import pathlib

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE_DIR = pathlib.Path("D:/software/langGraph")
os.environ["SVC_ENV"] = "dev"
os.environ["SVC_DATABASE_DSN"] = "sqlite+aiosqlite:///./smartsvc.db"
os.environ["SVC_FRONTEND_DIR"] = str(BASE_DIR / "frontend")


async def main():
    proc = await asyncio.create_subprocess_exec(
        str(BASE_DIR / "backend/.venv/Scripts/python.exe"), "-m", "uvicorn",
        "smartsvc.main:app", "--port", "8100", cwd=str(BASE_DIR / "backend"),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    await asyncio.sleep(9)
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            r = await page.goto("http://localhost:8100/app/assets/pages/chat.js")
            print("status:", r.status)
            body = await page.content()
            print("authHeaders in served file:", "authHeaders" in body)
            print("send fn in served file:", "await chatStream" in body)
            print("head:", body[:200])
            await browser.close()
    finally:
        proc.terminate()


if __name__ == "__main__":
    asyncio.run(main())
