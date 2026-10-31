"""FastAPI 入口。

    uv run uvicorn --factory app.main:create_app --port 8000

P1 的对话接口在后续 PR 里加；这里先有健康检查和服务的依赖装配。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse, Response

from .config import Settings, get_settings
from .kurumi.client import KurumiClient
from .tools.registry import ToolExecutor


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """transport 只给测试用，用来替换到 Java 的网络请求。"""

    # 创建应用时就读配置：缺少必填项时直接启动失败；认证依赖读 app.state.settings，不依赖 lifespan 是否执行
    s = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with httpx.AsyncClient(base_url=s.kurumi_api_url, timeout=s.kurumi_api_timeout_s,
                                     transport=transport) as http:
            app.state.tools = ToolExecutor(KurumiClient(http, s.agent_service_token.get_secret_value()))
            yield

    # 不开放 /docs、/redoc、/openapi.json：接口说明写在 agent/README.md
    app = FastAPI(title="KurumiStock Agent", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = s

    @app.exception_handler(HTTPException)
    async def code_errors(request: Request, exc: HTTPException) -> Response:
        # 带错误码的错误（例如 401 unauthenticated）输出成 {"code": ...}，和配额等其他错误的格式一致
        if isinstance(exc.detail, dict) and "code" in exc.detail:
            return JSONResponse(exc.detail, status_code=exc.status_code, headers=exc.headers)
        return await http_exception_handler(request, exc)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app

