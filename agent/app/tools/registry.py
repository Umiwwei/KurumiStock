"""给模型用的工具：名字、说明和参数 Schema 都从内部接口契约导出（ADR 0003），执行时转调 Java。

这一层不依赖 LangGraph，也不依赖具体的模型接口格式；编排层（app/graph/）把 ToolSpec 转成模型需要的格式。
写工具（P4，docs/agent/p4-write-plan.md D8）只生成待确认记录：模型只填请求体字段，幂等键和追溯信息由这里的代码填写。
是否提供写工具由状态图按门控决定（app/tools/write_gate.py），这里只负责执行。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from functools import cache
from typing import Any

from pydantic import ValidationError

from ..auth import CurrentUser
from ..contract.generated import OPERATIONS, WRITE_OPERATIONS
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
        # 金额（Decimal）pydantic 导出成「数字或字符串」，给模型只留数字。别的联合类型不动
        if {o.get("type") for o in non_null} == {"number", "string"} and len(non_null) == 2:
            non_null = [o for o in non_null if o.get("type") == "number"]
        if options and len(non_null) == 1:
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


@cache
def write_tool_specs() -> tuple[ToolSpec, ...]:
    """写工具。参数就是请求体字段，请求头不给模型看。调用方不要修改返回的 Schema。"""
    return tuple(
        ToolSpec(op.name, op.summary if not op.description else f"{op.summary}。{op.description}",
                 _clean(op.body.model_json_schema(by_alias=True)))
        for op in WRITE_OPERATIONS.values())


@dataclass(frozen=True)
class WriteOrigin:
    """生成待确认记录时由代码填写的追溯信息，模型指定不了。"""

    conversation_id: str | None
    prompt_ref: str
    # 这一轮的 ID，用来算幂等键
    turn_id: uuid.UUID = field(default_factory=uuid.uuid4)


def _error(code: str, **extra: Any) -> ToolResult:
    return ToolResult(False, json.dumps({"error": code, **extra}, ensure_ascii=False), code)


class ToolExecutor:
    def __init__(self, client: KurumiClient):
        self._client = client

    async def _call(self, name: str, args, user: CurrentUser, body=None):
        """调 Java。后台任务的令牌被拒绝（401）时先续签确认授权：还有效（令牌只是过期或轮换）就用新令牌重试一次；
        已撤销或过期则任务在下一个边界以 auth_expired 结束，这次调用照常返回错误。"""
        try:
            return await self._client.call(name, args, user.bearer, body)
        except KurumiApiError as e:
            credentials = user.credentials
            if e.status != 401 or credentials is None or credentials.refresh is None:
                raise
            if not await credentials.refresh():
                raise
            return await self._client.call(name, args, user.bearer, body)

    async def execute(self, name: str, args: dict[str, Any], user: CurrentUser,
                      origin: WriteOrigin | None = None) -> ToolResult:
        """执行一次工具调用。用户身份只来自 user（JWT），args 里的任何字段都不能改变它。

        写工具只有带 origin 才能执行：没打开写工具的轮次不传，模型编造工具名时和不存在的工具一样。
        """
        if origin is not None and name in WRITE_OPERATIONS:
            return await self._execute_write(name, args, user, origin)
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
            result = await self._call(name, parsed, user)
        except KurumiApiError as e:
            return _error(e.code)
        return ToolResult(True, result.raw)

    async def _execute_write(self, name: str, args: dict[str, Any], user: CurrentUser,
                             origin: WriteOrigin) -> ToolResult:
        """生成待确认记录。不会执行任何操作：确认只能由用户在前端发起。"""
        op = WRITE_OPERATIONS[name]
        try:
            # 请求体模型 extra="forbid"：模型多传 userId、价格之类的字段直接报错
            body = op.body.model_validate(args)
        except ValidationError as e:
            problems = [{"param": ".".join(str(p) for p in err["loc"]), "msg": err["msg"]} for err in e.errors()]
            return _error("invalid_arguments", problems=problems)
        # 同一轮、同一个工具、同样的参数用同一个键：响应丢失后模型重试，Java 返回已有的记录，不会多出一张卡片。
        # 不用模型给的工具调用 ID，那是模型能控制的。下一轮算新的操作（用户又说了一次）
        key = uuid.uuid5(origin.turn_id, f"{name}:{body.model_dump_json()}").hex
        headers = op.args.model_validate({"Idempotency-Key": key,
                                          "X-Agent-Conversation-Id": origin.conversation_id,
                                          "X-Agent-Prompt-Ref": origin.prompt_ref})
        try:
            result = await self._call(name, headers, user, body)
        except KurumiApiError as e:
            return _error(e.code)
        return ToolResult(True, result.raw)
