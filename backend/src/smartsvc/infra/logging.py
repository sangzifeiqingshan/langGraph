"""结构化日志（05 §9）：按 `SVC_LOG_JSON` 开关输出 JSON 或文本格式。

JSON 字段：ts / level / logger / msg / trace_id（如有）/ exc_info。
生产建议接入集中式平台（Loki/ELK），容器场景 stdout 由平台收集。
"""
from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from smartsvc.config import get_settings

_CONFIGURED = False

# P1-4：trace_id 全链路透传——中间件 set，formatter 自动注入，
# 业务代码无需在每个 logger 调用上传 extra
trace_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "trace_id", default=None)

# 需要降噪的第三方 logger
_QUIET = ("uvicorn.access", "httpx", "httpcore", "sqlalchemy.engine")


class JsonFormatter(logging.Formatter):
    """JSON 行格式：ts/level/logger/msg/trace_id + 可选堆栈。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        # extra 字段透传（trace_id/tool/run_id 等），排除标准属性
        std = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime",
                                                         "taskName"}
        for k, v in record.__dict__.items():
            if k not in std and not k.startswith("_"):
                payload[k] = v
        return json.dumps(payload, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    """文本格式：时间 级别 [logger] [trace_id] 消息"""

    def format(self, record: logging.LogRecord) -> str:
        tid = getattr(record, "trace_id", "")
        base = f"{self.formatTime(record, '%H:%M:%S')} {record.levelname:<5} [{record.name}]"
        tid = getattr(record, "trace_id", None) or trace_id_var.get()
        if tid:
            base += f" [{tid}]"
        line = f"{base} {record.getMessage()}"
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


def setup_logging() -> None:
    """幂等：重复调用只生效一次。"""
    global _CONFIGURED
    if _CONFIGURED:
        return
    s = get_settings()
    fmt: logging.Formatter
    if s.log_json:
        fmt = JsonFormatter()
    else:
        fmt = TextFormatter()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(fmt)

    root = logging.getLogger()
    root.setLevel(s.log_level.upper())
    root.handlers = [handler]

    # uvicorn 自己的 handler 会重复输出，收掉
    for name in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True

    for name in _QUIET:
        logging.getLogger(name).setLevel(logging.WARNING)

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    """返回普通 logger（已保证格式化）。

    注意：不用 LoggerAdapter——其 process() 会用 bind **覆盖**调用时的
    extra，导致 extra 里的 trace_id 静默丢失。调用方直接传 extra。
    """
    setup_logging()
    return logging.getLogger(name)

