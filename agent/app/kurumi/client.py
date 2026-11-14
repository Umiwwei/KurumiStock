"""Java 内部接口（/internal/agent/v1/*）的类型化客户端。

请求参数和响应都按 app/contract/generated.py（由契约生成）校验；错误是 RFC 9457 Problem Details，
转成 KurumiApiError，code 就是契约里的机器可读错误码。读接口遇到 5xx 或网络错误重试一次（ADR 0003）。

模型工具（OPERATIONS）和服务接口（SERVICE_OPERATIONS，P3 的记忆读写，模型调不到）都从这里调。
服务接口可以带请求头参数（Idempotency-Key）和 JSON 请求体。写接口带 Idempotency-Key 时也重试一次：
重试用的是同一个请求，键不变，Java 按键去重，第一次其实已经写进去的话会返回第一次的结果。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from ..attempts import current_attempt
from ..contract.generated import OPERATIONS, SERVICE_OPERATIONS, WRITE_OPERATIONS, Operation
from ..trace_context import TRACEPARENT_HEADER, current_traceparent

log = logging.getLogger(__name__)

SERVICE_TOKEN_HEADER = "X-Service-Token"
IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
ATTEMPT_HEADER = "X-Agent-Attempt"
# 重试前等一小会儿：Java 抖动或重启时，立刻重试大概率再碰上同样的错误
RETRY_DELAY_S = 0.2


class KurumiApiError(Exception):
    """调用失败。code 是契约里的错误码（如 stock_not_found），或者下面几个本地的码。"""

    # 本地错误码：Java 不可达、响应不符合契约
    UNAVAILABLE = "backend_unavailable"
    BAD_RESPONSE = "bad_response"

    def __init__(self, code: str, status: int | None = None, detail: str | None = None):
        super().__init__(f"{code} (status={status})")
        self.code = code
        self.status = status
        # 只用于日志，不给用户看
        self.detail = detail


@dataclass(frozen=True)
class ApiResult:
    data: BaseModel
    # 原始 JSON 响应体（已按契约校验），交给模型时直接用它，不经过浮点数转换
    raw: str


class KurumiClient:
    def __init__(self, http: httpx.AsyncClient, service_token: str):
        """http 的 base_url 指向 Java 后端。"""
        self._http = http
        self._service_token = service_token

    async def call(self, name: str, args: BaseModel, user_token: str | None,
                   body: BaseModel | None = None) -> ApiResult:
        """user_token 为 None 时不带 Authorization（任务授权的续签和撤销只凭服务令牌）。"""
        op = OPERATIONS.get(name) or WRITE_OPERATIONS.get(name) or SERVICE_OPERATIONS[name]
        if not isinstance(args, op.args):
            raise TypeError(f"{name} 的参数应为 {op.args.__name__}")
        if op.body is None and body is not None:
            raise TypeError(f"{name} 没有请求体")
        if op.body is not None and not isinstance(body, op.body):
            raise TypeError(f"{name} 的请求体应为 {op.body.__name__}")
        request = self._build(op, args, user_token, body)
        retries = 1 if op.method == "GET" or IDEMPOTENCY_KEY_HEADER in op.params_in else 0
        for attempt in range(retries + 1):
            try:
                response = await self._http.send(request)
            except httpx.TransportError as e:
                if attempt < retries:
                    await asyncio.sleep(RETRY_DELAY_S)
                    continue
                raise KurumiApiError(KurumiApiError.UNAVAILABLE, detail=type(e).__name__) from e
            if response.status_code >= 500 and attempt < retries:
                await asyncio.sleep(RETRY_DELAY_S)
                continue
            return self._parse(op, response)
        raise AssertionError("unreachable")

    def _build(self, op: Operation, args: BaseModel, user_token: str | None,
               body: BaseModel | None = None) -> httpx.Request:
        values: dict[str, Any] = args.model_dump(mode="json", by_alias=True, exclude_none=True)
        path = op.path
        query = {}
        extra_headers = {}
        for key, value in values.items():
            where = op.params_in.get(key)
            if where == "path":
                path = path.replace("{" + key + "}", quote(str(value), safe=""))
            elif where == "header":
                extra_headers[key] = str(value)
            else:
                query[key] = value
        headers = {
            **extra_headers,
            # 固定的认证头放在后面：参数里同名的头不能覆盖它们
            SERVICE_TOKEN_HEADER: self._service_token,
            "Accept": "application/json, application/problem+json",
        }
        if user_token is not None:
            headers["Authorization"] = f"Bearer {user_token}"
        traceparent = current_traceparent()
        if traceparent:
            headers[TRACEPARENT_HEADER] = traceparent
        # 恢复协议的 attempt（app/attempts.py）：Java 日志里能和 Agent 的事件对账；Java 不读它，也不影响幂等
        attempt = current_attempt.get()
        if attempt:
            headers[ATTEMPT_HEADER] = attempt
        content = None
        if body is not None:
            content = body.model_dump_json(by_alias=True, exclude_none=True).encode()
            headers["Content-Type"] = "application/json"
        return self._http.build_request(op.method, path, params=query, headers=headers, content=content)

    @staticmethod
    def _parse(op: Operation, response: httpx.Response) -> ApiResult:
        if response.is_success:
            try:
                return ApiResult(op.response.model_validate_json(response.content), response.text)
            except ValidationError as e:
                log.warning("内部接口 %s 的响应不符合契约: %s", op.name, e.errors(include_input=False))
                raise KurumiApiError(KurumiApiError.BAD_RESPONSE, response.status_code, str(e)) from e
        code, detail = "internal" if response.status_code >= 500 else KurumiApiError.BAD_RESPONSE, None
        try:
            problem = response.json()
        except ValueError:
            problem = None
        if isinstance(problem, dict):
            code = str(problem.get("code") or code)
            detail = problem.get("detail")
        # Problem 的 detail 只用于日志和调试；不记请求头（里面有令牌）和响应体
        log.warning("内部接口 %s 失败: status=%s code=%s detail=%s", op.name, response.status_code, code, detail)
        raise KurumiApiError(code, response.status_code, detail)
