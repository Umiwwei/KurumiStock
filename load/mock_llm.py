"""压测用的假模型：兼容 OpenAI 流式接口，不调用任何外部服务，也不花钱。

用户消息带 ``[tool]`` 时先返回一次 get_account 工具调用，这样 Agent → Java 的链路也会被压到；其余直接流式回答。
耗时可配：MOCK_FIRST_CHUNK_MS（首个 chunk 前）、MOCK_CHUNK_MS（chunk 间隔）、MOCK_CHUNKS（文本 chunk 数）。

用法（依赖用 agent 的虚拟环境）：agent/.venv/bin/python load/mock_llm.py --port 18999
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections.abc import AsyncIterator
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

FIRST_CHUNK_S = int(os.environ.get("MOCK_FIRST_CHUNK_MS") or "300") / 1000
CHUNK_S = int(os.environ.get("MOCK_CHUNK_MS") or "20") / 1000
CHUNKS = int(os.environ.get("MOCK_CHUNKS") or "30")
if FIRST_CHUNK_S < 0 or CHUNK_S < 0 or CHUNKS < 1:
    raise ValueError("假模型等待时间必须非负，MOCK_CHUNKS 必须大于 0")

app = FastAPI()


def chunk(delta: dict[str, Any], finish_reason: str | None = None) -> str:
    return "data: " + json.dumps({
        "id": "mock", "object": "chat.completion.chunk", "created": 0, "model": "mock",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }) + "\n\n"


def usage(output_tokens: int) -> str:
    return "data: " + json.dumps({
        "id": "mock", "object": "chat.completion.chunk", "created": 0, "model": "mock", "choices": [],
        "usage": {"prompt_tokens": 500, "completion_tokens": output_tokens, "total_tokens": 500 + output_tokens},
    }) + "\n\n"


def wants_tool(body: dict[str, Any]) -> bool:
    messages = body.get("messages") or []
    last = messages[-1] if messages else {}
    has_tool = any(t.get("function", {}).get("name") == "get_account" for t in body.get("tools") or [])
    return has_tool and last.get("role") == "user" and "[tool]" in str(last.get("content"))


async def stream(body: dict[str, Any]) -> AsyncIterator[str]:
    await asyncio.sleep(FIRST_CHUNK_S)
    if wants_tool(body):
        yield chunk({"role": "assistant", "tool_calls": [{
            "index": 0, "id": "call_mock", "type": "function",
            "function": {"name": "get_account", "arguments": "{}"},
        }]})
        yield chunk({}, "tool_calls")
        yield usage(10)
    else:
        for i in range(CHUNKS):
            yield chunk({"role": "assistant", "content": f"片段{i} "})
            await asyncio.sleep(CHUNK_S)
        yield chunk({}, "stop")
        yield usage(CHUNKS)
    yield "data: [DONE]\n\n"


@app.post("/chat/completions")
async def completions(request: Request) -> StreamingResponse:
    return StreamingResponse(stream(await request.json()), media_type="text/event-stream")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18999)
    args = parser.parse_args()
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
