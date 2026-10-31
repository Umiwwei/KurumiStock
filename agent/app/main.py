"""FastAPI 入口。

    uv run uvicorn --factory app.main:create_app --port 8000

P1 的对话接口在后续 PR 里加；这里先有健康检查和服务的依赖装配。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from .config import Settings, get_settings
from .kurumi.client import KurumiClient
from .tools.registry import ToolExecutor


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """transport 只给测试用，用来替换到 Java 的网络请求。"""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        s = settings or get_settings()
        async with httpx.AsyncClient(base_url=s.kurumi_api_url, timeout=s.kurumi_api_timeout_s,
                                     transport=transport) as http:
            app.state.settings = s
            app.state.tools = ToolExecutor(KurumiClient(http, s.agent_service_token.get_secret_value()))
            yield

    app = FastAPI(title="KurumiStock Agent", version="0.1.0", lifespan=lifespan)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app

