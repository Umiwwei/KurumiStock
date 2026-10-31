"""给模型用的工具：名字、说明和参数 Schema 都从内部接口契约导出（ADR 0003），执行时转调 Java。

这一层不依赖 LangGraph，也不依赖具体的模型接口格式；编排层（app/graph/）把 ToolSpec 转成模型需要的格式。
P1 只有只读工具；写工具在 P4 加，届时只生成待确认记录。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from typing import Any

from pydantic import ValidationError

from ..auth import CurrentUser
from ..contract.generated import OPERATIONS
from ..kurumi.client import KurumiApiError, KurumiClient


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    # 交给模型的内容：成功时是 Java 返回的 JSON，失败时是 {"error": 错误码, ...}
    content: str
    error: str | None = None


def _clean(schema: Any) -> Any:
    """去掉 pydantic 生成的 title，把「可选参数」的 anyOf[X, null] 收成 X，Schema 更短、模型更好懂。"""
    if isinstance(schema, dict):
        options = schema.get("anyOf")
        non_null = [o for o in options or [] if o != {"type": "null"}]
        if options and len(options) == 2 and len(non_null) == 1:
            rest = {k: v for k, v in schema.items() if k != "anyOf"}
            schema = {**non_null[0], **rest}
            if schema.get("default", ...) is None:
                del schema["default"]
        return {k: _clean(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list):
        return [_clean(v) for v in schema]
    return schema


@cache
def tool_specs() -> tuple[ToolSpec, ...]:
    """契约生成的类型不会变，只算一次。调用方不要修改返回的 Schema。"""
    specs = []
    for op in OPERATIONS.values():
        description = op.summary if not op.description else f"{op.summary}。{op.description}"
        specs.append(ToolSpec(op.name, description, _clean(op.args.model_json_schema(by_alias=True))))
    return tuple(specs)


def _error(code: str, **extra: Any) -> ToolResult:
    return ToolResult(False, json.dumps({"error": code, **extra}, ensure_ascii=False), code)


class ToolExecutor:
    def __init__(self, client: KurumiClient):
        self._client = client

    async def execute(self, name: str, args: dict[str, Any], user: CurrentUser) -> ToolResult:
        """执行一次工具调用。用户身份只来自 user（JWT），args 里的任何字段都不能改变它。"""
        op = OPERATIONS.get(name)
        if op is None:
            return _error("unknown_tool", tool=name)
        try:
            parsed = op.args.model_validate(args)
        except ValidationError as e:
            # 告诉模型哪个参数不对，方便它改正后重试；不含用户数据
            problems = [{"param": ".".join(str(p) for p in err["loc"]), "msg": err["msg"]} for err in e.errors()]
            return _error("invalid_arguments", problems=problems)
        try:
            result = await self._client.call(name, parsed, user.token)
        except KurumiApiError as e:
            return _error(e.code)
        return ToolResult(True, result.raw)
