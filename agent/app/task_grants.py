"""Java 任务级授权的客户端（ADR 0029 第 2 条）：换取、续签、撤销。

任务行里只存 grant_id；令牌只在内存里，由 ``TaskCredentials`` 持有。这里的错误只有三类，调用方据此决定怎么办：

- ``GrantInactive``：续签返回 401 task_grant_inactive，授权已撤销或过期。任务以 failed + auth_expired 结束，不重试；
- ``GrantRejected``：换取被 Java 明确拒绝（委托无效、已换给别的任务、授权已撤销、scope 超出）。重试同样的请求没用；
- ``GrantUnavailable``：5xx、超时、网络错误、响应不符合契约。临时故障，调用方按退避重试。

令牌和委托都不进日志：异常只带错误码和状态码。
"""

from __future__ import annotations

import asyncio
import logging

from .auth import TaskCredentials
from .contract.generated import SERVICE_OPERATIONS, TaskGrant, TaskGrantRevoked
from .kurumi.client import KurumiApiError, KurumiClient

log = logging.getLogger(__name__)

# 任务只需要读和记忆；propose 不在任务令牌里（写工具在后台任务里不可达）
TASK_SCOPES = ["read", "memory"]
INACTIVE = "task_grant_inactive"
# 换取、撤销遇到临时故障时的重试：换取在用户请求里，不能拖太久；撤销失败由启动和定时清扫补
ATTEMPTS = 3
RETRY_DELAY_S = 0.3


class GrantInactive(Exception):
    """授权已撤销或已过期（Java 返回 401 task_grant_inactive）。"""


class GrantRejected(Exception):
    def __init__(self, code: str, status: int | None):
        super().__init__(f"{code} (status={status})")
        self.code = code
        self.status = status


class GrantUnavailable(Exception):
    """临时故障，不是授权失效。"""


def _classify(error: KurumiApiError) -> Exception:
    if error.status == 401 and error.code == INACTIVE:
        return GrantInactive()
    if error.status is not None and 400 <= error.status < 500 and error.code != KurumiApiError.BAD_RESPONSE:
        return GrantRejected(error.code, error.status)
    return GrantUnavailable(error.code)


def credentials_of(grant: TaskGrant) -> TaskCredentials:
    return TaskCredentials(grant.grantId, grant.token, float(grant.expiresAt), float(grant.notAfter))


class TaskGrantClient:
    def __init__(self, client: KurumiClient, *, retry_delay_s: float = RETRY_DELAY_S):
        self._client = client
        self._retry_delay_s = retry_delay_s

    async def _call(self, name: str, args, user_token: str | None = None, body=None, *, attempts: int = 1):
        for attempt in range(attempts):
            try:
                return (await self._client.call(name, args, user_token, body)).data
            except KurumiApiError as e:
                failure = _classify(e)
                if isinstance(failure, GrantUnavailable) and attempt + 1 < attempts:
                    await asyncio.sleep(self._retry_delay_s)
                    continue
                raise failure from None
        raise AssertionError("unreachable")

    async def exchange(self, delegation: str, task_id: str) -> TaskCredentials:
        """用委托换授权。对同一个委托和任务幂等，所以临时故障可以放心重试。"""
        op = SERVICE_OPERATIONS["create_task_grant"]
        body = op.body(taskId=task_id, scopes=list(TASK_SCOPES))
        grant = await self._call("create_task_grant", op.args(), delegation, body, attempts=ATTEMPTS)
        assert isinstance(grant, TaskGrant)
        return credentials_of(grant)

    async def renew(self, grant_id: str) -> TaskGrant:
        """续签一次，不在内部重试：续签协程自己按退避重试。"""
        args = SERVICE_OPERATIONS["renew_task_grant"].args.model_validate({"grantId": grant_id})
        grant = await self._call("renew_task_grant", args)
        assert isinstance(grant, TaskGrant)
        return grant

    async def revoke(self, grant_id: str) -> None:
        """撤销，幂等。临时故障重试几次后抛 GrantUnavailable，由调用方留给定时清扫。"""
        args = SERVICE_OPERATIONS["revoke_task_grant"].args.model_validate({"grantId": grant_id})
        revoked = await self._call("revoke_task_grant", args, attempts=ATTEMPTS)
        assert isinstance(revoked, TaskGrantRevoked)
