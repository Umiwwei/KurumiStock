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


async def admission(request: Request, user: CurrentUser) -> JSONResponse | None:
    breaker = request.app.state.breaker
    if breaker.is_open:
        return reject(status.HTTP_503_SERVICE_UNAVAILABLE, Rejection(AGENT_UNAVAILABLE, breaker.retry_after_s()))
    exhausted = request.app.state.monthly_budget.check()
    if exhausted:
        return reject(status.HTTP_503_SERVICE_UNAVAILABLE, exhausted)
    rejection = (request.app.state.limiter.acquire(user.user_id)
                 or await request.app.state.budget.check(user.user_id, user.admin))
    return reject(status.HTTP_429_TOO_MANY_REQUESTS, rejection) if rejection else None


async def submit(request: Request, user: CurrentUser, text: str, conversation_id: str | None, *,
                 idempotency_key: str | None = None, internal: bool = False) -> Task | JSONResponse:
    rejected = await admission(request, user)
    if rejected is not None:
        return rejected
    try:
        task, _ = await request.app.state.tasks.create(user, text, conversation_id,
                                                       idempotency_key=idempotency_key, internal=internal)
        return task
    except TaskRejected as exc:
        code = exc.code
        # 任务授权（ADR 0029）：auth_expired 登录已过期，task_grant_conflict 同一个委托已换给别的任务或授权已撤销
        # （用新的委托重试），task_grant_rejected Java 拒绝了换取（配置或版本问题），backend_unavailable Java 暂时不可用
        response_status = {"conversation_busy": 409, "idempotency_conflict": 409,
                           "task_limit_exceeded": 429, "tasks_disabled": 404, "auth_expired": 401,
                           "task_grant_conflict": 409, "task_grant_rejected": 502,
                           "backend_unavailable": 503}.get(code)
        if response_status is None:
            raise
        return JSONResponse({"code": code}, status_code=response_status,
                            headers={"Retry-After": "60" if response_status == 429 else "5"}
                            if response_status in (429, 503) else None)
