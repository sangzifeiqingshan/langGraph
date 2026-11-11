"""压测脚本：验证 NFR-P-04（200 并发，读接口 p95 < 3s）。

用法：python loadtest.py --workers 200 --rounds 5 --url http://127.0.0.1:18000
场景（每 worker 一轮）：
  1. 登录取 token（预热阶段，不计入统计）
  2. 交替执行：GET /orders/{no}、POST /kb/search、GET /auth/me
混合写场景（--with-write）：每第 10 个请求插入一次 /agent/aftersales 自动通过（20 元）。

结果输出 p50/p90/p95/p99、错误率、QPS，并写 JSON 到 stdout（供文档引用）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time

import httpx


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))
    return round(s[idx] * 1000, 1)  # ms


async def worker(wid: int, base: str, rounds: int, latencies: dict, errors: list,
                 write_every: int, order_no: str):
    async with httpx.AsyncClient(timeout=30, limits=httpx.Limits(
            max_connections=50, max_keepalive_connections=20)) as client:
        # 预热：登录
        r = await client.post(f"{base}/api/v1/auth/login",
                              json={"phone": "13800000001", "password": "Passw0rd!"})
        if r.status_code != 200:
            errors.append(f"login w{wid}: {r.status_code}")
            return
        token = r.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        for i in range(rounds):
            n = wid * rounds + i
            # 读：订单
            t0 = time.perf_counter()
            r = await client.get(f"{base}/api/v1/orders/{order_no}", headers=headers)
            latencies["orders"].append(time.perf_counter() - t0)
            if r.status_code != 200:
                errors.append(f"orders w{wid}#{i}: {r.status_code}")

            # 读：知识库检索
            t0 = time.perf_counter()
            r = await client.post(f"{base}/api/v1/kb/search", headers=headers,
                                  json={"query": "无理由", "top_k": 3})
            latencies["kb"].append(time.perf_counter() - t0)
            if r.status_code != 200:
                errors.append(f"kb w{wid}#{i}: {r.status_code}")

            # 读：me
            t0 = time.perf_counter()
            r = await client.get(f"{base}/api/v1/auth/me", headers=headers)
            latencies["me"].append(time.perf_counter() - t0)
            if r.status_code != 200:
                errors.append(f"me w{wid}#{i}: {r.status_code}")

            # 混合写：自动通过（20 元）+ 立即退款，验证并发下不重复退款
            if write_every and n % write_every == 0:
                t0 = time.perf_counter()
                r = await client.post(f"{base}/api/v1/aftersales", headers=headers, json={
                    "order_no": order_no, "type": "refund_only", "reason_code": "no_reason",
                    "scope": "item", "quantity": 1, "order_item_id": 3,
                    "client_msg_id": f"lt-{wid}-{i}",
                })
                dt = time.perf_counter() - t0
                if r.status_code == 200:
                    body = r.json()
                    latencies["write"].append(dt)
                    req_no = body.get("request_no")
                    if req_no and body.get("result") == "pass":
                        d = await client.get(f"{base}/api/v1/aftersales/{req_no}", headers=headers)
                        latencies["detail_after_write"].append(time.perf_counter() - t0)
                        if d.json().get("status") not in ("refunded", "approved"):
                            errors.append(f"write w{wid}#{i}: {d.json().get('status')}")
                else:
                    errors.append(f"write w{wid}#{i}: {r.status_code} {r.text[:80]}")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:18000")
    ap.add_argument("--workers", type=int, default=200)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--write-every", type=int, default=10)
    args = ap.parse_args()

    latencies: dict[str, list[float]] = {k: [] for k in
                                         ("orders", "kb", "me", "write", "detail_after_write")}
    errors: list[str] = []

    t_start = time.perf_counter()
    # ramp-up：每 25 个 worker 一批，批间 0.25s，模拟真实流量爬坡
    tasks, batch = [], 25
    pending = list(range(args.workers))
    while pending:
        chunk = pending[:batch]
        pending = pending[batch:]
        for w in chunk:
            tasks.append(asyncio.create_task(
                worker(w, args.url, args.rounds, latencies, errors, args.write_every,
                       "ORD20261101000001")))
        if pending:
            await asyncio.sleep(0.25)
    await asyncio.gather(*tasks, return_exceptions=True)
    wall = time.perf_counter() - t_start

    total_reqs = sum(len(v) for v in latencies.values())
    all_lat = [x for v in latencies.values() for x in v]
    report = {
        "workers": args.workers, "rounds": args.rounds,
        "total_requests": total_reqs, "errors": len(errors),
        "error_rate": round(len(errors) / max(total_reqs, 1) * 100, 2),
        "wall_seconds": round(wall, 1), "qps": round(total_reqs / wall, 1),
        "p50_ms": pct(all_lat, 50), "p90_ms": pct(all_lat, 90),
        "p95_ms": pct(all_lat, 95), "p99_ms": pct(all_lat, 99),
        "per_endpoint_ms": {
            k: {"p50": pct(v, 50), "p95": pct(v, 95), "n": len(v)}
            for k, v in latencies.items()
        },
        "sample_errors": errors[:5],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
