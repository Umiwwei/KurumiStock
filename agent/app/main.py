"""FastAPI 入口。

    uv run uvicorn --factory app.main:create_app --port 8000
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from . import prompts
from .api import router
from .auth import assert_runtime_environment
from .budget import BudgetedModel, MonthlyBudget, Prices
from .chat import ChatService
from .checkpointing import open_saver
from .config import Settings, get_settings
from .graph.turn import TurnLimits
from .journal import TurnJournal
from .kurumi.client import KurumiClient
from .logs import configure_logging
from .memory import ConversationStore
from .memory_service import MemoryService
from .metrics import MeteredModel
from .model import ChatModel, OpenAICompatibleModel, close_model
from .otel import Telemetry, create_telemetry
from .providers import build_models, resolve_providers, with_failover
from .quota import DailyTokenBudget, JournalUsageStore, QuotaConfig, RateLimiter
from .retrieval_client import build_retriever
from .task_api import router as task_router
from .task_grants import TaskGrantClient
from .tasks import TaskRegistry
from .tools.registry import ToolExecutor
from .trace_context import TRACE_ID_HEADER, TRACEPARENT_HEADER, TraceContextMiddleware
from .tracing import Tracer, create_tracer

VERSION = "0.1.0"


def _models(s: Settings) -> list[OpenAICompatibleModel]:
    configs = resolve_providers(
        user_agent=f"kurumistock-agent/{VERSION}",
        opencode_key=s.opencode_api_key.get_secret_value() if s.opencode_api_key else None,
        deepseek_key=s.deepseek_api_key.get_secret_value() if s.deepseek_api_key else None,
        opencode_base_url=s.opencode_base_url, opencode_model=s.opencode_model,
        deepseek_base_url=s.model_base_url, deepseek_model=s.model_name, release_profile=s.release_profile)
    if not configs:
        raise RuntimeError("没有配置 OPENCODE_API_KEY 或 DEEPSEEK_API_KEY")
    return build_models(configs, fixed_session=s.model_session_id)


def _provider(base_url: str) -> str:
    """指标里的供应商标签：只能是有限的几个值，不用完整地址。"""
    host = urlparse(base_url).hostname or "unknown"
    for name in ("deepseek", "opencode"):
        if name in host:
            return name
    return "other"


def create_app(settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None,
               model: ChatModel | None = None, tracer: Tracer | None = None,
               quota: QuotaConfig | None = None, monthly_budget: MonthlyBudget | None = None,
               telemetry: Telemetry | None = None) -> FastAPI:
    """transport、model、tracer、quota、monthly_budget 只给测试用：替换网络请求、模型、追踪、配额和预算。"""
    # 创建应用时就读配置：缺少必填项时直接启动失败；认证依赖读 app.state.settings，不依赖 lifespan 是否执行
    if settings is None:
        assert_runtime_environment()
    s = settings or get_settings()
    if settings is None and s.agent_db_url is None:
        raise ValueError("Agent 服务必须配置 AGENT_DB_URL；进程内存储只用于显式构造的测试应用")
    # 只在真实启动（uvicorn --factory，不传 settings）时配置；测试传 settings，不动全局日志
    if settings is None:
        configure_logging(s.log_format, s.log_level)
    q = quota or QuotaConfig(daily_tokens_user=s.daily_tokens_user, daily_tokens_admin=s.daily_tokens_admin,
                             requests_per_minute=s.requests_per_minute)

    observability = telemetry or create_telemetry(s.otel_endpoint, capture_content=s.trace_content, version=VERSION)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # 启动时就加载提示词：注册表或 PROMPT_OVERRIDE_* 指向不存在的版本时直接启动失败
        # 提示词和工具一起切换，回滚时不会出现「提示词说能交易、手上没工具」（p4-write-plan D11）
        prompt = prompts.load("system_write" if s.write_tools_enabled else "system")
        async with (httpx.AsyncClient(base_url=s.kurumi_api_url, timeout=s.kurumi_api_timeout_s,
                                      transport=transport) as http,
                    httpx.AsyncClient(timeout=8.0, trust_env=False) as retrieval_http):
            chat_models: list[ChatModel] = [model] if model is not None else list(_models(s))
            app.state.limiter = RateLimiter(q.requests_per_minute)
            # 前端上报单独限流：不占用户发消息的额度
            app.state.telemetry_limiter = RateLimiter(q.requests_per_minute)
            app.state.monthly_budget = monthly_budget or MonthlyBudget(
                s.monthly_budget_cny, Prices(s.price_input_cny, s.price_cached_input_cny, s.price_output_cny),
                s.state_dir / "budget.json")
            # RAG（D5）：只在 RAG_ENABLED=true 时构造检索器；关闭时既不构造也不加载向量模型，
            # 对话行为与 P1 完全一致（done 里没有 citations）。构造本身不加载模型（首次检索才加载）。
            retriever = build_retriever(s, http=retrieval_http) if s.rag_enabled else None
            # 先查全站额度再调模型；重试和熔断在里层
            # 指标放在每个供应商的重试里面，时间才是单次请求的；重试和熔断按供应商分开，全部熔断时接口才返回 503
            metered = [MeteredModel(m, observability.metrics,
                                    provider=_provider(getattr(m, "base_url", s.model_base_url)),
                                    prices=app.state.monthly_budget.prices)
                       for m in chat_models]
            resilient, app.state.breaker = with_failover(metered, q.breaker_cooldown_s,
                                                         app.state.monthly_budget.record_failover)
            budgeted = BudgetedModel(resilient, app.state.monthly_budget)
            kurumi = KurumiClient(http, s.agent_service_token.get_secret_value())
            # 长期记忆（P3）：只在 MEMORY_ENABLED=true 时构造；关闭时不加载抽取提示词、不调记忆接口。
            # 抽取和对话用同一个计费模型，花费计入月度预算
            memories = (MemoryService(kurumi, budgeted, prompts.load("memory_extract"), s.memory_extract_timeout_s)
                        if s.memory_enabled else None)
            if s.release_profile in ("production", "candidate-go") and s.agent_db_url is None:
                raise ValueError("发布配置必须配置 AGENT_DB_URL，不能以进程内历史代替持久日志")
            journal = TurnJournal(s.agent_db_url.get_secret_value()) if s.agent_db_url is not None else None
            # 用户日额度（ADR 0029 F3）：有持久库时存在 agent_runtime.usage_daily，重启后不清零；
            # 没有库（只有测试应用）用进程内计数
            app.state.budget = DailyTokenBudget(q.daily_tokens_user, q.daily_tokens_admin,
                                                store=JournalUsageStore(journal) if journal is not None else None)
            # LangGraph checkpoint（ADR 0029）：只在有持久库且开启恢复时打开。saver 的表由 app.journal_migrate 建，
            # 这里不建表、不升级，版本已经在 TurnJournal 启动时校验过
            saver = None
            if journal is not None and s.recovery_enabled:
                try:
                    saver = await open_saver(s.agent_db_url.get_secret_value())
                except BaseException:
                    await journal.aclose()
                    raise
                saver.on_committed = lambda thread_id, checkpoint_id: journal.acall(
                    "checkpoint_committed", thread_id, checkpoint_id)
            app.state.chat = ChatService(
                model=budgeted,
                tools=ToolExecutor(kurumi),
                memory=journal or ConversationStore(),
                prompt=prompt,
                tracer=tracer or observability.tracer or create_tracer(
                    s.langfuse_public_key,
                    s.langfuse_secret_key.get_secret_value() if s.langfuse_secret_key else None,
                    s.langfuse_host),
                limits=TurnLimits(max_tool_calls=s.max_tool_calls,
                                  max_output_tokens=s.model_max_tokens,
                                  max_task_output_tokens=(s.task_max_output_tokens
                                                          if s.task_max_output_tokens is not None
                                                          else s.model_max_tokens),
                                  max_total_tokens=s.task_max_tokens,
                                  wall_clock_s=s.task_wall_clock_s,
                                  tool_result_max_chars=s.tool_result_max_chars),
                budget=app.state.budget,
                retriever=retriever,
                memories=memories,
                metrics=observability.metrics,
                write_tools=s.write_tools_enabled,
                report_provider_usage=s.report_provider_usage,
                checkpointer=saver,
            )
            # M2 进程内任务注册表：与 /v1/chat 共用同一个 TurnRunner（状态图、会话记忆、预算、追踪）。
            # 默认关闭（AGENT_TASKS_ENABLED=false），HTTP 层按 tasks.enabled 决定是否暴露 /v1/tasks。
            app.state.tasks = TaskRegistry(
                app.state.chat.runner,
                enabled=s.tasks_enabled,
                concurrency=s.task_concurrency,
                max_per_user=s.task_max_per_user,
                retention_s=s.task_retention_s,
                event_max=s.task_event_max,
                sse_max_per_user=s.task_sse_max_per_user,
                journal=journal,
                grants=TaskGrantClient(kurumi),
                recovery_enabled=s.recovery_enabled,
            )
            # 重启后自动恢复满足条件的任务（判定和短路已在构造时完成，这里拉起需要续签、读 checkpoint 的部分）
            app.state.tasks.start_recovery()
            async def sweep_grants() -> None:
                try:
                    await app.state.tasks.sweep_grants()
                except Exception:
                    logging.getLogger(__name__).warning("任务授权清扫失败，将重试")

            async def clean_journal() -> None:
                # 启动后马上补撤销一次（上次进程退出前没撤销成功的、重启后被标成 interrupted 的任务的授权）。
                # 放在后台：Java 不可用时不能拖住启动
                await sweep_grants()
                while True:
                    await asyncio.sleep(60)
                    try:
                        await journal.acall("purge")
                    except Exception:
                        logging.getLogger(__name__).warning("交互日志过期清理失败，将重试")
                    await sweep_grants()

            cleaner = asyncio.create_task(clean_journal()) if journal is not None else None
            try:
                yield
            finally:
                # 先让后台任务收尾（running → interrupted 并通知订阅者），再关模型客户端
                await app.state.tasks.shutdown()
                if cleaner is not None:
                    cleaner.cancel()
                    await asyncio.gather(cleaner, return_exceptions=True)
                if memories is not None:
                    await memories.aclose()
                if saver is not None:
                    await saver.conn.close()
                if journal is not None:
                    await journal.aclose()
                for chat_model in chat_models:
                    await close_model(chat_model)
                observability.shutdown()

    # 不开放 /docs、/redoc、/openapi.json：接口说明写在 agent/README.md
    app = FastAPI(title="KurumiStock Agent", version=VERSION, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = s
    app.state.metrics = observability.metrics
    app.include_router(router)
    app.include_router(task_router)
    # 只用 Authorization 头传令牌，不用 Cookie，所以不开 allow_credentials。
    # 请求头逐个放行前端实际发的：建任务带 Idempotency-Key，事件流重连带 Last-Event-ID；不要放宽成 *
    # 清单和 frontend/src/core/services/AgentService.ts 发的头保持一致，前端加头时同步改这里和 test_app_main.py
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in s.cors_allowed_origins.split(",") if o.strip()],
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "Last-Event-ID", TRACEPARENT_HEADER],
        expose_headers=["Retry-After", TRACE_ID_HEADER],
    )
    # 最后添加的在最外层：CORS 预检和被拒绝的跨域请求也带上 Trace ID
    app.add_middleware(TraceContextMiddleware)

    @app.exception_handler(HTTPException)
    async def code_errors(request: Request, exc: HTTPException) -> Response:
        # 带错误码的错误（例如 401 unauthenticated）输出成 {"code": ...}，和其他错误的格式一致
        if isinstance(exc.detail, dict) and "code" in exc.detail:
            return JSONResponse(exc.detail, status_code=exc.status_code, headers=exc.headers)
        return await http_exception_handler(request, exc)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
