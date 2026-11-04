"""Agent 服务的日志配置：写到 stdout，每条带 trace_id；部署时用 JSON，本地默认是文本。

第三方库默认只输出 WARNING 以上，只放开 app 和 uvicorn。httpx 的 INFO 日志带完整 URL
和查询参数，docs/security.md 要求日志不含主机名和参数。
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Literal

from .trace_context import current_trace_id

LogFormat = Literal["text", "json"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]

_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


class _TraceIdFilter(logging.Filter):
    """在 handler 上取 trace_id：record 是谁创建的都能带上，第三方库的日志也一样。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = current_trace_id() or "-"
        return True


class _StripQueryString(logging.Filter):
    """uvicorn 的访问日志带查询串，这里只留路径；参数顺序见 uvicorn 的 access_logger.info。"""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            record.args = (args[0], args[1], args[2].split("?", 1)[0], args[3], args[4])
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": "agent",
            "logger": record.name,
            "message": record.getMessage(),
        }
        trace_id = getattr(record, "trace_id", "-")
        if trace_id != "-":
            entry["trace_id"] = trace_id
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def configure_logging(log_format: LogFormat = "text", level: LogLevel = "INFO") -> None:
    """配置 root 和 uvicorn 的日志，重复调用会替换之前的 handler。"""
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_TraceIdFilter())
    handler.setFormatter(JsonFormatter() if log_format == "json" else logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s [%(trace_id)s] %(message)s"))

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.WARNING)
    logging.getLogger("app").setLevel(level)

    # uvicorn 启动时给自己的 logger 配了 handler：去掉，统一走 root
    for name in _UVICORN_LOGGERS:
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
        logger.setLevel(logging.INFO)
    # 不直接关掉访问日志：它是普通请求在 Agent 这边唯一的一行，关了就查不到一个 ID 经过了 Agent
    logging.getLogger("uvicorn.access").filters[:] = [_StripQueryString()]
