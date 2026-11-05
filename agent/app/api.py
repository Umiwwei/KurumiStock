"""对话接口（给前端用）。用户身份只来自 Authorization: Bearer <Java 签发的 JWT>。

    POST /v1/chat                          {"message": "...", "conversationId": "可选"} → text/event-stream
    DELETE /v1/conversations/{id}          清空一个会话（开了长期记忆时先等本人还没做完的记忆抽取）
    GET /v1/quota                          今天已用和可用的 token
    GET /v1/budget                         全站本月、今日的花费和限额（只给管理员）

事件格式见 app/chat.py。开始对话前先检查配额（app/quota.py），不通过时不建立事件流，直接返回：
429 {"code": "rate_limited" | "daily_quota_exceeded"}、
503 {"code": "agent_unavailable" | "budget_daily_exhausted" | "budget_monthly_exhausted"}，都带 Retry-After（秒）。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .auth import CurrentUser, current_user
from .budget import MonthlyBudget
from .chat import ChatService
from .metrics import AgentMetrics, instrument_sse
from .quota import AGENT_UNAVAILABLE, CircuitBreaker, DailyTokenBudget, RateLimiter, Rejection
from .sse import sse

router = APIRouter(prefix="/v1")
CONVERSATION_ID = r"^[0-9a-f]{32}$"
User = Annotated[CurrentUser, Depends(current_user)]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=2000)
    conversationId: str | None = Field(default=None, pattern=CONVERSATION_ID)


def reject(status_code: int, rejection: Rejection) -> JSONResponse:
    """把配额/预算拒绝转成 `{"code": ...}` + Retry-After。任务接口（app/task_api.py）也用同一个格式。"""
    return JSONResponse({"code": rejection.code}, status_code=status_code,
                        headers={"Retry-After": str(rejection.retry_after_s)})


@router.post("/chat", response_model=None)
async def chat(body: ChatRequest, request: Request, user: User) -> StreamingResponse | JSONResponse:
    service: ChatService = request.app.state.chat
    limiter: RateLimiter = request.app.state.limiter
    budget: DailyTokenBudget = request.app.state.budget
    breaker: CircuitBreaker = request.app.state.breaker
    # 先看熔断：服务不可用期间的重试不占用户的频率配额
    if breaker.is_open:
        return reject(status.HTTP_503_SERVICE_UNAVAILABLE, Rejection(AGENT_UNAVAILABLE, breaker.retry_after_s()))
    # 全站额度用尽：只停用 AI 助手，不调用任何收费模型
    monthly_budget: MonthlyBudget = request.app.state.monthly_budget
    exhausted = monthly_budget.check()
    if exhausted:
        return reject(status.HTTP_503_SERVICE_UNAVAILABLE, exhausted)
    rejection = limiter.acquire(user.user_id) or budget.check(user.user_id, user.admin)
    if rejection:
        return reject(status.HTTP_429_TOO_MANY_REQUESTS, rejection)

    async def stream() -> AsyncIterator[str]:
        async for event in service.turn(user, body.message, body.conversationId):
            yield sse(event)

    return StreamingResponse(instrument_sse(stream(), request.app.state.metrics, "chat"),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# 这个请求只有一个数字。边读边查，不把超长的请求体读进内存；Agent 不一定在 nginx 后面
CLIENT_TIMING_MAX_BYTES = 1024


class ClientTimingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 上限 10 分钟：比这更久的不是首字延迟，是前端时钟或页面挂起
    # strict：宽松模式下 true 会变成 1，"12" 会变成 12
    firstDeltaMs: float = Field(ge=0, le=600_000, allow_inf_nan=False, strict=True)


@router.post("/telemetry/client-timing", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def client_timing(request: Request, user: User) -> Response | JSONResponse:
    """前端上报用户 TTFT（ADR 0020）：只收这一个数，需要登录、单独限流，不把 Collector 暴露给浏览器。"""
    rejection = request.app.state.telemetry_limiter.acquire(user.user_id)
    if rejection:
        return reject(status.HTTP_429_TOO_MANY_REQUESTS, rejection)
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > CLIENT_TIMING_MAX_BYTES:
            return JSONResponse({"code": "body_too_large"}, status_code=413)
    # 自己解析：FastAPI 的 422 会回显输入，NaN 没法序列化成 JSON，会变成 500
    try:
        body = ClientTimingRequest.model_validate_json(bytes(raw))
    except ValidationError:
        return JSONResponse({"code": "invalid_body"}, status_code=422)
    metrics: AgentMetrics = request.app.state.metrics
    metrics.record_client_time_to_first_delta(body.firstDeltaMs / 1000)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(conversation_id: Annotated[str, Path(pattern=CONVERSATION_ID)], request: Request,
                              user: User) -> Response:
    service: ChatService = request.app.state.chat
    if service.memories is not None:
        # 先等这个用户还在后台做的记忆抽取（有上限），清空之后不会再有来自之前几轮的写入
        await service.memories.wait_idle(user.user_id)
    service.memory.delete(user.user_id, conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/quota")
async def quota(request: Request, user: User) -> dict[str, int]:
    budget: DailyTokenBudget = request.app.state.budget
    return {"usedTokens": budget.used(user.user_id), "limitTokens": budget.limit(user.admin)}


@router.get("/budget")
async def budget(request: Request, user: User) -> dict[str, Any]:
    if not user.admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "forbidden"})
    return request.app.state.monthly_budget.snapshot()
