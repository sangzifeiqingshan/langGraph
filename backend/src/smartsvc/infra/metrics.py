"""轻量 Prometheus 指标（P1-5）：手写实现，避免引入重型依赖。

暴露指标（main.py 挂 /metrics）：
- smartsvc_graph_runs_total{route,status}
- smartsvc_tool_calls_total{tool,status}
- smartsvc_tool_latency_seconds_bucket{tool,le}（简化为直方图分桶）
- smartsvc_refund_total{status}
- smartsvc_http_requests_total{method,path,status}

线程/协程安全：asyncio 单线程场景下 dict 操作无竞争；多 worker 进程各自导出。
"""
from __future__ import annotations

import time
from collections import defaultdict
from typing import Any

_lock_free: dict[str, float] = {}          # 简化：单事件循环场景，无需锁
_counters: dict[str, float] = defaultdict(float)
_samples: dict[str, list[float]] = defaultdict(list)
_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

METRICS_APP = object()   # 占位避免空模块告警


def _key(name: str, labels: dict[str, Any]) -> str:
    if not labels:
        return name
    pairs = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
    return f"{name}{{{pairs}}}"


def inc(name: str, value: float = 1.0, **labels: Any) -> None:
    _counters[_key(name, labels)] += value


def observe(name: str, value: float, **labels: Any) -> None:
    _samples[_key(name, labels)].append(value)


def timeit() -> Any:
    """装饰器/上下文两用计时（供 gateway 等调用）。"""
    class _T:
        def __enter__(self):
            self.t0 = time.perf_counter()
            return self

        def __exit__(self, *exc):  # noqa: ANN002, ANN003
            self.elapsed = time.perf_counter() - self.t0
            return False

    return _T()


def render() -> str:
    """Prometheus 文本格式导出。"""
    lines: list[str] = []

    for k, v in sorted(_counters.items()):
        lines.append(f"{k} {v}")
    for k, samples in sorted(_samples.items()):
        lines.append(f"{k}_count {len(samples)}")
        lines.append(f"{k}_sum {round(sum(samples), 6)}")
        # 直方图分桶
        cum = 0
        for b in _BUCKETS:
            cum = sum(1 for x in samples if x <= b)
            lines.append(f'{k}_bucket{{le="{b}"}} {cum}')
        lines.append(f'{k}_bucket{{le="+Inf"}} {len(samples)}')
        del cum
    return "\n".join(lines) + "\n"


def snapshot() -> dict[str, float]:
    """JSON 视图（/readyz 或调试用）。"""
    return {k: round(v, 4) for k, v in sorted(_counters.items())}
