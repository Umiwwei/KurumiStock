"""从 Java 生成的内部接口契约（docs/api/agent-internal-v1.yaml）生成 Python 端的类型（ADR 0003）。

    uv run python -m app.contract.gen           # 重新生成 app/contract/generated.py
    uv run python -m app.contract.gen --check   # 生成结果和文件不一致时返回 1（tests/test_app_codegen.py 也会检查）

生成的内容：
- 每个 components.schemas 对应一个 pydantic 响应模型；
- 每个接口（operationId 就是工具名）对应一个参数模型 `<工具名>Args`，模型的工具参数 Schema 就从它导出；
- `OPERATIONS`：工具名 → 请求方法、路径、参数位置、响应模型、说明。这张表就是模型工具表（app/tools/registry.py）
  和 MCP 只读工具的来源；
- `SERVICE_OPERATIONS`：契约里标了 `x-agent-tool: "false"` 的接口（例如记忆读写，P3），只给 Agent 服务自己调用，
  **不是模型工具**，不进 `OPERATIONS`，MCP 也看不到。这类接口可以有请求头参数和 JSON 请求体；
- `WRITE_OPERATIONS`：标了 `x-agent-tool: "write"` 的写工具（P4，只生成待确认记录）。**单独一张表**，`OPERATIONS`
  因此仍然只有只读接口，MCP 不可能意外拿到写接口。请求体字段就是模型的参数（请求体模型 `extra="forbid"`），
  请求头（必带 `Idempotency-Key`）由 Agent 代码填写，模型指定不了。

只支持契约里实际用到的那部分 OpenAPI 3.1；遇到不认识的写法直接报错，而不是生成错的类型。
"""

from __future__ import annotations

import argparse
import keyword
import sys
from pathlib import Path
from typing import Any

import yaml

from app.context_policy import TOOL_SOURCES

AGENT_DIR = Path(__file__).resolve().parents[2]
CONTRACT = AGENT_DIR.parent / "docs/api/agent-internal-v1.yaml"
OUTPUT = Path(__file__).resolve().parent / "generated.py"

_SCALARS = {
    ("string", None): "str",
    ("string", "date"): "dt.date",
    ("string", "date-time"): "dt.datetime",
    ("number", None): "Decimal",
    ("integer", "int32"): "int",
    ("integer", "int64"): "int",
    ("integer", None): "int",
    ("boolean", None): "bool",
}


_METHODS = {"get", "post", "put", "patch", "delete"}


def _ref_name(ref: str) -> str:
    prefix = "#/components/schemas/"
    if not ref.startswith(prefix):
        raise ValueError(f"不支持的 $ref: {ref}")
    return ref[len(prefix):]


def _type(prop: dict[str, Any]) -> tuple[str, bool]:
    """返回 (Python 类型, 是否可以为 null)。"""
    if "$ref" in prop:
        return _ref_name(prop["$ref"]), False
    if "oneOf" in prop:
        options = prop["oneOf"]
        non_null = [o for o in options if o.get("type") != "null"]
        if len(non_null) != 1 or len(options) != 2:
            raise ValueError(f"只支持「某类型或 null」的 oneOf: {prop}")
        return _type(non_null[0])[0], True
    types = prop.get("type")
    nullable = False
    if isinstance(types, list):
        nullable = "null" in types
        rest = [t for t in types if t != "null"]
        if len(rest) != 1:
            raise ValueError(f"不支持的联合类型: {types}")
        types = rest[0]
    if types == "array":
        return f"list[{_type(prop['items'])[0]}]", nullable
    if types == "string" and "enum" in prop:
        return "Literal[" + ", ".join(repr(v) for v in prop["enum"]) + "]", nullable
    key = (types, prop.get("format"))
    if key not in _SCALARS:
        key = (types, None)
    if key not in _SCALARS:
        raise ValueError(f"不支持的类型: {prop}")
    return _SCALARS[key], nullable


def _field_args(prop: dict[str, Any], *, description: str | None = None) -> list[str]:
    args = []
    mapping = {"minLength": "min_length", "maxLength": "max_length", "minimum": "ge", "maximum": "le",
               "pattern": "pattern"}
    for key, arg in mapping.items():
        if key == "pattern" and "enum" in prop:
            continue  # 已经是 Literal，正则重复且对 Literal 没有意义
        if key in prop:
            args.append(f"{arg}={prop[key]!r}")
    desc = description or prop.get("description")
    if desc:
        args.append(f"description={desc!r}")
    return args


def _check_name(name: str) -> str:
    if not name.isidentifier() or keyword.iskeyword(name):
        raise ValueError(f"字段名不能直接用作 Python 标识符: {name}")
    return name


def _param_name(name: str) -> tuple[str, list[str]]:
    """参数名是 Python 关键字（例如 from）时，字段名加下划线，用 alias 保留原名。
    请求头（Idempotency-Key）转成小写下划线的字段名，同样用 alias 保留原名。"""
    if keyword.iskeyword(name):
        return name + "_", [f"alias={name!r}"]
    if "-" in name:
        return _check_name(name.lower().replace("-", "_")), [f"alias={name!r}"]
    return _check_name(name), []


def _model(name: str, schema: dict[str, Any], *, strict: bool = False) -> list[str]:
    """strict：写工具的请求体，字段就是模型的参数，多传、拼错要报错（不能像响应模型那样忽略）。"""
    if schema.get("type") != "object":
        raise ValueError(f"{name} 不是 object")
    required = set(schema.get("required", []))
    lines = [f"class {name}({'_Args' if strict else '_Model'}):"]
    if schema.get("description"):
        lines.append(f"    {schema['description']!r}")
        lines.append("")
    if not schema.get("properties"):
        raise ValueError(f"{name} 没有字段，生成器不支持空对象")
    for field, prop in sorted(schema.get("properties", {}).items()):
        py, nullable = _type(prop)
        args = _field_args(prop)
        attr = _check_name(field)
        if nullable or (schema.get("required") is not None and field not in required):
            # 可以为 null，或者契约写明了 required 而这个字段不在其中
            lines.append(f"    {attr}: {py} | None = Field({', '.join(['default=None', *args])})")
        else:
            # 契约没写 required 时（springdoc 的默认），非 null 字段按必有处理：Java 序列化时总是输出所有字段
            lines.append(f"    {attr}: {py} = Field({', '.join(args)})")
    return lines


def _resolve(node: dict[str, Any]) -> dict[str, Any]:
    if "$ref" in node:
        raise ValueError(f"参数不支持 $ref: {node}")
    return node


def _args_model(op_id: str, op: dict[str, Any], *, kind: str) -> tuple[list[str], dict[str, str]]:
    lines = [f"class {op_id}_args(_Args):"]
    where: dict[str, str] = {}
    params = [_resolve(p) for p in op.get("parameters", [])]
    if not params:
        lines.append("    pass")
    # 只读工具的参数都是模型填的，只能在路径和查询串里（模型不该能指定请求头）。
    # 服务接口的参数都是代码填的；写工具模型只填请求体，这里的请求头也是代码填的
    allowed = ("path", "query") if kind == "true" else ("path", "query", "header")
    for p in params:
        if p["in"] not in allowed:
            raise ValueError(f"{op_id}: 不支持 in={p['in']} 的参数")
        name, alias = _param_name(p["name"])
        where[p["name"]] = p["in"]
        schema = p["schema"]
        py, _ = _type(schema)
        args = alias + _field_args(schema, description=p.get("description"))
        if p.get("required"):
            lines.append(f"    {name}: {py} = Field({', '.join(args)})")
        elif "default" in schema:
            lines.append(f"    {name}: {py} = Field(default={schema['default']!r}{''.join(', ' + a for a in args)})")
        else:
            lines.append(f"    {name}: {py} | None = Field(default=None{''.join(', ' + a for a in args)})")
    return lines, where


def generate(contract: Path = CONTRACT) -> str:
    spec = yaml.safe_load(contract.read_text(encoding="utf-8"))
    out = [
        f"# 由 `python -m app.contract.gen` 从 docs/api/{contract.name} 生成，不要手改。",
        "# ruff: noqa: E501",
        '"""Agent 内部接口的类型：响应模型、各工具的参数模型和接口表。"""',
        "",
        "from __future__ import annotations",
        "",
        "import datetime as dt",
        "from dataclasses import dataclass",
        "from decimal import Decimal",
        "from typing import Literal",
        "",
        "from pydantic import BaseModel, ConfigDict, Field",
        "",
        f"CONTRACT_VERSION = {spec['info']['version']!r}",
        "",
        "",
        "class _Model(BaseModel):",
        "    # Java 加了新字段（兼容变更）时照常解析",
        '    model_config = ConfigDict(extra="ignore")',
        "",
        "",
        "class _Args(BaseModel):",
        "    # 模型多传、拼错参数时报错，而不是被静默忽略。参数名是 Python 关键字（from）时字段名带下划线，按原名传",
        '    model_config = ConfigDict(extra="forbid", populate_by_name=True)',
        "",
        "",
        "@dataclass(frozen=True)",
        "class Operation:",
        "    name: str",
        "    method: str",
        "    path: str",
        "    summary: str",
        "    description: str | None",
        "    args: type[_Args]",
        "    params_in: dict[str, str]  # 参数原名 → path / query / header",
        "    response: type[_Model]",
        "    body: type[BaseModel] | None = None  # JSON 请求体的模型；只有服务接口和写工具会有",
        "    content_source: str = 'unknown'  # 服务声明的返回内容来源，未知来源默认关闭写能力",
        "",
    ]
    ops = []
    for path, item in sorted(spec["paths"].items()):
        for key, op in sorted(item.items()):
            if key not in _METHODS:
                raise ValueError(f"{path}: 不支持路径级别的 {key}，生成器只认识 {sorted(_METHODS)}")
            ops.append((op["operationId"], key.upper(), path, op))

    strict_bodies = {_request_body(op["operationId"], op) for _, _, _, op in ops if _kind(op) == "write"}
    for name, schema in sorted(spec["components"]["schemas"].items()):
        out += ["", *_model(name, schema, strict=name in strict_bodies), ""]

    entries: list[str] = []
    service_entries: list[str] = []
    write_entries: list[str] = []
    for op_id, method, path, op in sorted(ops):
        kind = _kind(op)
        source = op.get("x-agent-content-source")
        # 服务接口（x-agent-tool: false）不进模型上下文，还可以声明 system（例如任务授权，返回的是令牌不是内容）
        allowed_sources = TOOL_SOURCES | {"system"} if kind == "false" else TOOL_SOURCES
        if source not in allowed_sources:
            raise ValueError(f"{op_id}: 必须声明有效的 x-agent-content-source")
        lines, where = _args_model(op_id, op, kind=kind)
        out += ["", *lines, ""]
        ok = op.get("responses", {}).get("200", {}).get("content", {}).get("application/json", {}).get("schema")
        if not ok or "$ref" not in ok:
            raise ValueError(f"{op_id}: 需要 200 响应，内容是 application/json 并 $ref 到 components.schemas")
        body = _request_body(op_id, op)
        if body and kind == "true":
            raise ValueError(f"{op_id}: 只读工具不能有请求体（写操作要标 x-agent-tool: write，走 P4 的待确认机制）")
        if kind == "write" and not body:
            raise ValueError(f"{op_id}: 写工具的参数放在请求体里")
        if kind == "write" and not any(p["in"] == "header" and p["name"] == "Idempotency-Key" and p.get("required")
                                       for p in op.get("parameters", [])):
            raise ValueError(f"{op_id}: 写工具必须带必填的 Idempotency-Key（ADR 0003）")
        {"true": entries, "false": service_entries, "write": write_entries}[kind].append(
            f"    {op_id!r}: Operation({op_id!r}, {method!r}, {path!r}, {op.get('summary', '')!r}, "
            f"{op.get('description')!r}, {op_id}_args, {where!r}, {_ref_name(ok['$ref'])}"
            f", body={body or 'None'}, content_source={source!r}),"
        )
    # 模型按名字排序输出，前面的可能引用后面的（Watchlist → WatchlistItem）：显式重建，不依赖隐式重建
    names = sorted(spec["components"]["schemas"])
    out += ["", f"for _m in ({', '.join(names)},):", "    _m.model_rebuild()"]
    out += ["", "# 只读的模型工具：tools.yaml 的只读工具、MCP 工具都从这里来。这里不能出现写接口",
            "OPERATIONS: dict[str, Operation] = {", *entries, "}"]
    out += ["", "# 写工具（x-agent-tool: write）：只生成待确认记录，模型只填请求体。MCP 不读这张表",
            "WRITE_OPERATIONS: dict[str, Operation] = {", *write_entries, "}"]
    out += ["", "# 只给 Agent 服务自己调用的接口（x-agent-tool: false），不是模型工具",
            "SERVICE_OPERATIONS: dict[str, Operation] = {", *service_entries, "}", ""]
    return "\n".join(out)


def _kind(op: dict[str, Any]) -> str:
    """x-agent-tool 的取值：true（只读工具，默认）、false（服务接口）、write（写工具）。"""
    flag = str(op.get("x-agent-tool", "true")).lower()
    if flag not in ("true", "false", "write"):
        raise ValueError(f"{op['operationId']}: x-agent-tool 只能是 true、false 或 write，收到 {flag!r}")
    return flag


def _request_body(op_id: str, op: dict[str, Any]) -> str | None:
    """JSON 请求体的模型名；没有请求体时返回 None。"""
    body = op.get("requestBody")
    if body is None:
        return None
    schema = body.get("content", {}).get("application/json", {}).get("schema")
    if not schema or "$ref" not in schema or not body.get("required"):
        raise ValueError(f"{op_id}: 请求体必须是必填的 application/json，并 $ref 到 components.schemas")
    return _ref_name(schema["$ref"])


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.contract.gen")
    parser.add_argument("--check", action="store_true", help="只检查 generated.py 是否过期")
    args = parser.parse_args()
    code = generate()
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != code:
            print("app/contract/generated.py 已过期，运行 uv run python -m app.contract.gen 重新生成")
            return 1
        return 0
    OUTPUT.write_text(code, encoding="utf-8")
    print(f"已生成 {OUTPUT.relative_to(AGENT_DIR)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
