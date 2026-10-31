"""Java 内部接口（/internal/agent/v1/*）的类型化客户端。

请求参数和响应都按 app/contract/generated.py（由契约生成）校验；错误是 RFC 9457 Problem Details，
转成 KurumiApiError，code 就是契约里的机器可读错误码。读接口遇到 5xx 或网络错误重试一次（ADR 0003）。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from ..contract.generated import OPERATIONS, Operation

log = logging.getLogger(__name__)

SERVICE_TOKEN_HEADER = "X-Service-Token"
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

    async def call(self, name: str, args: BaseModel, user_token: str) -> ApiResult:
        op = OPERATIONS[name]
        if not isinstance(args, op.args):
            raise TypeError(f"{name} 的参数应为 {op.args.__name__}")
        request = self._build(op, args, user_token)
        retries = 1 if op.method == "GET" else 0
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

    def _build(self, op: Operation, args: BaseModel, user_token: str) -> httpx.Request:
        values: dict[str, Any] = args.model_dump(mode="json", by_alias=True, exclude_none=True)
        path = op.path
        query = {}
        for key, value in values.items():
            if op.params_in.get(key) == "path":
                path = path.replace("{" + key + "}", quote(str(value), safe=""))
            else:
                query[key] = value
        headers = {
            SERVICE_TOKEN_HEADER: self._service_token,
            "Authorization": f"Bearer {user_token}",
            "Accept": "application/json, application/problem+json",
        }
        return self._http.build_request(op.method, path, params=query, headers=headers)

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
