"""FastAPI 入口。

    uv run uvicorn --factory app.main:create_app --port 8000
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from . import prompts
from .api import router
from .chat import ChatService
from .config import Settings, get_settings
from .kurumi.client import KurumiClient
from .memory import ConversationStore
from .model import ChatModel, OpenAICompatibleModel
from .quota import CircuitBreaker, DailyTokenBudget, QuotaConfig, RateLimiter, ResilientModel
from .tools.registry import ToolExecutor
from .tracing import Tracer, create_tracer


def _model(s: Settings) -> ChatModel:
    if s.deepseek_api_key is None:
        raise RuntimeError("没有配置 DEEPSEEK_API_KEY")
    return OpenAICompatibleModel(s.model_base_url, s.deepseek_api_key.get_secret_value(), s.model_name)


def create_app(settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None,
               model: ChatModel | None = None, tracer: Tracer | None = None,
               quota: QuotaConfig | None = None) -> FastAPI:
    """transport、model、tracer、quota 只给测试用：替换到 Java 的网络请求、模型、追踪和配额参数。"""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        s = settings or get_settings()
        q = quota or QuotaConfig(daily_tokens_user=s.daily_tokens_user, daily_tokens_admin=s.daily_tokens_admin,
                                 requests_per_minute=s.requests_per_minute)
        # 启动时就加载提示词：注册表或 PROMPT_OVERRIDE_* 指向不存在的版本时直接启动失败
        prompt = prompts.load("system")
        async with httpx.AsyncClient(base_url=s.kurumi_api_url, timeout=s.kurumi_api_timeout_s,
                                     transport=transport) as http:
            app.state.settings = s
            app.state.limiter = RateLimiter(q.requests_per_minute)
            app.state.budget = DailyTokenBudget(q.daily_tokens_user, q.daily_tokens_admin)
            app.state.breaker = CircuitBreaker(q.breaker_cooldown_s)
            app.state.chat = ChatService(
                model=ResilientModel(model or _model(s), app.state.breaker),
                tools=ToolExecutor(KurumiClient(http, s.agent_service_token.get_secret_value())),
                memory=ConversationStore(),
                prompt=prompt,
                tracer=tracer or create_tracer(
                    s.langfuse_public_key,
                    s.langfuse_secret_key.get_secret_value() if s.langfuse_secret_key else None,
                    s.langfuse_host),
                budget=app.state.budget,
            )
            yield

    app = FastAPI(title="KurumiStock Agent", version="0.1.0", lifespan=lifespan)
    app.include_router(router)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
