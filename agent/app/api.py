"""对话接口（给前端用）。用户身份只来自 Authorization: Bearer <Java 签发的 JWT>。

    POST /v1/chat                          {"message": "...", "conversationId": "可选"} → text/event-stream
    DELETE /v1/conversations/{id}          清空一个会话

事件格式见 app/chat.py。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .auth import CurrentUser, current_user
from .chat import ChatService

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


@router.post("/chat")
async def chat(body: ChatRequest, request: Request, user: User) -> StreamingResponse:
    service: ChatService = request.app.state.chat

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
