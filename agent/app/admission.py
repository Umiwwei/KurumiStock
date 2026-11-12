"""两种对话入口共用的准入和任务创建。"""

from __future__ import annotations

from fastapi import Request, status
from fastapi.responses import JSONResponse

from .auth import CurrentUser
from .quota import AGENT_UNAVAILABLE, Rejection
from .tasks import Task, TaskRejected


def reject(status_code: int, rejection: Rejection) -> JSONResponse:
    return JSONResponse({"code": rejection.code}, status_code=status_code,
                        headers={"Retry-After": str(rejection.retry_after_s)})


def admission(request: Request, user: CurrentUser) -> JSONResponse | None:
    breaker = request.app.state.breaker
    if breaker.is_open:
        return reject(status.HTTP_503_SERVICE_UNAVAILABLE, Rejection(AGENT_UNAVAILABLE, breaker.retry_after_s()))
    exhausted = request.app.state.monthly_budget.check()
    if exhausted:
        return reject(status.HTTP_503_SERVICE_UNAVAILABLE, exhausted)
    rejection = (request.app.state.limiter.acquire(user.user_id)
                 or request.app.state.budget.check(user.user_id, user.admin))
    return reject(status.HTTP_429_TOO_MANY_REQUESTS, rejection) if rejection else None


async def submit(request: Request, user: CurrentUser, text: str, conversation_id: str | None, *,
                 idempotency_key: str | None = None, internal: bool = False) -> Task | JSONResponse:
    rejected = admission(request, user)
    if rejected is not None:
        return rejected
    try:
        task, _ = await request.app.state.tasks.create(user, text, conversation_id,
                                                       idempotency_key=idempotency_key, internal=internal)
        return task
    except TaskRejected as exc:
        code = exc.code
        response_status = {"conversation_busy": 409, "idempotency_conflict": 409,
                           "task_limit_exceeded": 429, "tasks_disabled": 404}.get(code)
        if response_status is None:
            raise
        return JSONResponse({"code": code}, status_code=response_status,
                            headers={"Retry-After": "60"} if response_status == 429 else None)
