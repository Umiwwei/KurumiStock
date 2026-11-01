"""MCP 只读工具：从 tools.yaml 和内部接口契约生成，不硬编码工具列表。

- 工具集合 = `agent/evals/tools.yaml` 里 `kind: read` 的每一项；`kind: write` 永远不会注册进来（ADR 0017）；
- 每个只读工具必须在 `app/contract/generated.py` 的 `OPERATIONS` 里有同名接口（tools.yaml 的 `api`
  和契约一致由 tests/test_contract.py 保证），参数 JSON Schema 由该接口的参数 pydantic 模型导出；
- 描述用 tools.yaml 的 description；执行时只做「校验参数 → 从 Bearer JWT 取身份 → 用 KurumiClient
  转发给 Java」，自身不含业务逻辑，也不直连业务库。

用户身份只来自调用方 JWT：MCP 层已校验当前 HTTP 请求的 Bearer token（见 auth.py），这里从同一个请求的
Authorization 头取原文转发给 Java（Java 会再校验并只从 sub 取 userId）；工具的 JSON 参数里没有 userId
之类的身份入口，多余字段会被契约模型的 extra="forbid" 拒绝。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from mcp.server.mcpserver.tools import Tool
from mcp.server.mcpserver.utilities.func_metadata import ArgModelBase, FuncMetadata
from mcp.types import CallToolResult, TextContent
from pydantic import ValidationError

from app.contract.generated import OPERATIONS, Operation
from evals.schema import Tool as CatalogTool

log = logging.getLogger(__name__)

CATALOG_PATH = Path(__file__).resolve().parents[1] / "evals" / "tools.yaml"
# 工具函数统一用 **kwargs 收参数，SDK 通过这个约定的名字把 Context 注入进来（见 build_tool）
CONTEXT_KWARG = "ctx"

# 工具的执行函数：参数已按契约校验、身份已从 JWT 取出，只负责转发（由 server.py 注入 KurumiClient）
CallBackend = Callable[[str, Any, str], Awaitable[CallToolResult]]


@dataclass(frozen=True)
class ReadToolSpec:
    """一个对外暴露的只读工具：来自 tools.yaml，参数 Schema 来自契约。"""

    name: str
    description: str
    parameters: dict[str, Any]


def load_read_tools(path: Path = CATALOG_PATH) -> tuple[ReadToolSpec, ...]:
    """读 tools.yaml 里的只读工具，并和契约对齐。返回顺序与 tools.yaml 一致，便于测试对照。"""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    catalog = [CatalogTool.model_validate(item) for item in raw]
    specs: list[ReadToolSpec] = []
    drift: list[str] = []
    for tool in catalog:
        if tool.kind != "read":
            continue
        op = OPERATIONS.get(tool.name)
        if op is None:
            drift.append(tool.name)
            continue
        specs.append(ReadToolSpec(tool.name, tool.description, op.args.model_json_schema(by_alias=True)))
    if drift:
        # 契约和工具目录不一致是部署错误，启动时直接失败，避免对外暴露一个调不通的工具
        raise ValueError(f"tools.yaml 里的只读工具在内部接口契约里不存在：{', '.join(drift)}")
    if not specs:
        raise ValueError(f"{path} 里没有只读工具")
    return tuple(specs)


def build_tools(call_backend: CallBackend, path: Path = CATALOG_PATH) -> list[Tool]:
    """把 tools.yaml 的只读工具注册成 MCP Tool，参数校验用契约的参数模型。"""
    return [_build_tool(spec, call_backend) for spec in load_read_tools(path)]


@cache
def _arg_model(name: str) -> type[ArgModelBase]:
    """契约参数模型 + SDK 需要的 dump 能力。缓存：模型只建一次。"""
    op = OPERATIONS[name]
    return type(f"{op.args.__name__}McpArgs", (op.args, ArgModelBase), {"__module__": __name__})


def _build_tool(spec: ReadToolSpec, call_backend: CallBackend) -> Tool:
    op: Operation = OPERATIONS[spec.name]

    async def call_tool(**kwargs: Any) -> CallToolResult:
        context = kwargs.pop(CONTEXT_KWARG, None)
        token = _bearer_token(context)
        if token is None:
            # 正常路径上 MCP 鉴权中间件已经拦掉了没有 token 的请求，这里只是兜底；不回显任何请求内容
            log.warning("工具 %s 的请求没有 Bearer token，拒绝执行", spec.name)
            return error_result("unauthenticated")
        try:
            args = op.args.model_validate(kwargs)
        except ValidationError:
            # SDK 已经用同一个参数模型校验过一遍（见 _arg_model），这里是防御性兜底
            return error_result("invalid_arguments")
        return await call_backend(op.name, args, token)

    return Tool(
        fn=call_tool,
        name=spec.name,
        description=spec.description,
        parameters=spec.parameters,
        fn_metadata=FuncMetadata(arg_model=_arg_model(spec.name)),
        is_async=True,
        context_kwarg=CONTEXT_KWARG,
    )


def _bearer_token(context: Any) -> str | None:
    """从触发本次工具调用的 HTTP 请求里取用户原始 JWT。

    MCP 的鉴权中间件已经用同一个 Authorization 头校验过身份（JwtTokenVerifier），这里取的是同一个请求
    的原文，用于转发给 Java；不把 token 交给模型，也不写日志。
    """
    try:
        headers = context.request_context.request.headers or {}
    except (AttributeError, ValueError):
        return None
    authorization = next((value for key, value in headers.items() if key.lower() == "authorization"), None)
    scheme, _, token = (authorization or "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        return None
    return token


def error_result(code: str, status: int | None = None) -> CallToolResult:
    """给模型的错误结果：只有错误码和 HTTP 状态，不含 token、连接串或 Java 的调试细节。"""
    payload: dict[str, Any] = {"error": code}
    if status is not None:
        payload["status"] = status
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
        is_error=True,
    )


def success_result(raw: str) -> CallToolResult:
    """成功时把 Java 返回的原始 JSON 文本交给模型，不做浮点数/日期转换。"""
    return CallToolResult(content=[TextContent(type="text", text=raw)])


__all__ = ["CATALOG_PATH", "ReadToolSpec", "build_tools", "error_result", "load_read_tools", "success_result"]
