import asyncio
import json
import os
import sys
import pathlib
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE_DIR = pathlib.Path("D:/software/langGraph")
os.environ["SVC_ENV"] = "dev"
os.environ["SVC_DATABASE_DSN"] = "sqlite+aiosqlite:///./smartsvc.db"
os.environ["SVC_CHECKPOINT_DSN"] = "postgresql://app_rw:app_rw@127.0.0.1:55432/smartsvc"
os.environ["SVC_FRONTEND_DIR"] = str(BASE_DIR / "frontend")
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


def wait_up():
    for _ in range(40):
        try:
            urllib.request.urlopen(B.replace("/api/v1", "") + "/healthz", timeout=2)
            return True
        except Exception:
            import time
            time.sleep(1)
    return False
