"""SSE 序列化：/v1/chat 的对话事件和 /v1/tasks 的任务事件共用同一套 wire 格式。

一条事件：

    event: <事件类型>
    data: <JSON>

任务事件多一行 `id: <seq>`（断线重连时客户端用 Last-Event-ID 带回）。心跳是 SSE 注释行 `: ping`，
没有 event/data 行。快照事件（event: snapshot）由调用方用 `format_sse()` 生成，没有 id 行。
"""

from __future__ import annotations

import json
from typing import Any

# 心跳：SSE 注释行，客户端解析时忽略
PING = ": ping\n\n"


def _dump(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def format_sse(kind: str, data: dict[str, Any], *, event_id: int | None = None) -> str:
    """拼一条 SSE 事件；event_id 不为空时先写 `id:` 行（任务事件的 seq）。"""
    lines = [f"event: {kind}", f"data: {_dump(data)}"]
    if event_id is not None:
        lines.insert(0, f"id: {event_id}")
    return "\n".join(lines) + "\n\n"


def sse(event: dict[str, Any]) -> str:
    """对话事件（/v1/chat）：事件名取 type，data 是去掉 type 的其余字段。"""
    return format_sse(event["type"], {k: v for k, v in event.items() if k != "type"})


def sse_with_id(event: dict[str, Any]) -> str:
    """任务事件（/v1/tasks）：data 去掉 type 和 seq，并带上 seq 的 `id:` 行。"""
    return format_sse(event["type"], {k: v for k, v in event.items() if k not in ("type", "seq")},
                      event_id=event["seq"])
