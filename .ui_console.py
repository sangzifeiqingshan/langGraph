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
            page = await browser.new_page(viewport={"width": 1440, "height": 900})
            errors, bad, logs = [], [], []
            page.on("pageerror", lambda e: errors.append(str(e)[:200]))
            page.on("response", lambda r: bad.append(f"{r.status} {r.url}") if r.status >= 400 else None)
            page.on("console", lambda m: logs.append(m.type + ":" + m.text[:200]))
            await page.goto("http://localhost:8100/app/", wait_until="networkidle")
            await page.wait_for_timeout(2000)
            print("URL:", page.url)
            print("404/错误响应:")
            for b in bad[:10]:
                print("  ", b)
            print("pageerrors:")
            for e in errors[:3]:
                print("  ", e)
            print("console:")
            for l in logs[:8]:
                print("  ", l[:160])
            await browser.close()
    finally:
        proc.terminate()


if __name__ == "__main__":
    asyncio.run(main())
