"""对话接口（给前端用）。用户身份只来自 Authorization: Bearer <Java 签发的 JWT>。

    POST /v1/chat                          {"message": "...", "conversationId": "可选"} → text/event-stream
    DELETE /v1/conversations/{id}          清空一个会话
    GET /v1/quota                          今天已用和可用的 token
    GET /v1/budget                         全站本月、今日的花费和限额（只给管理员）

事件格式见 app/chat.py。开始对话前先检查配额（app/quota.py），不通过时不建立事件流，直接返回：
429 {"code": "rate_limited" | "daily_quota_exceeded"}、
503 {"code": "agent_unavailable" | "budget_daily_exhausted" | "budget_monthly_exhausted"}，都带 Retry-After（秒）。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .auth import CurrentUser, current_user
from .budget import MonthlyBudget
from .chat import ChatService
from .quota import AGENT_UNAVAILABLE, CircuitBreaker, DailyTokenBudget, RateLimiter, Rejection

router = APIRouter(prefix="/v1")
CONVERSATION_ID = r"^[0-9a-f]{32}$"
User = Annotated[CurrentUser, Depends(current_user)]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=2000)
    conversationId: str | None = Field(default=None, pattern=CONVERSATION_ID)


def sse(event: dict[str, Any]) -> str:
    kind = event["type"]
    data = {k: v for k, v in event.items() if k != "type"}
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def _reject(status_code: int, rejection: Rejection) -> JSONResponse:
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
        return _reject(status.HTTP_503_SERVICE_UNAVAILABLE, Rejection(AGENT_UNAVAILABLE, breaker.retry_after_s()))
    # 全站额度用尽：只停用 AI 助手，不调用任何收费模型
    monthly_budget: MonthlyBudget = request.app.state.monthly_budget
    exhausted = monthly_budget.check()
    if exhausted:
        return _reject(status.HTTP_503_SERVICE_UNAVAILABLE, exhausted)
    rejection = limiter.acquire(user.user_id) or budget.check(user.user_id, user.admin)
    if rejection:
        return _reject(status.HTTP_429_TOO_MANY_REQUESTS, rejection)

    async def stream() -> AsyncIterator[str]:
        async for event in service.turn(user, body.message, body.conversationId):
            yield sse(event)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(conversation_id: Annotated[str, Path(pattern=CONVERSATION_ID)], request: Request,
                              user: User) -> Response:
    request.app.state.chat.memory.delete(user.user_id, conversation_id)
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
