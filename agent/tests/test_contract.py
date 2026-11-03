"""工具目录和 Java 生成的内部接口契约（docs/api/agent-internal-v1.yaml）必须对得上。"""

from pathlib import Path

import pytest
import yaml

CONTRACT = Path(__file__).resolve().parents[2] / "docs/api/agent-internal-v1.yaml"


def _all_operations() -> dict[str, tuple[str, dict]]:
    spec = yaml.safe_load(CONTRACT.read_text())
    return {
        op["operationId"]: (f"{method.upper()} {path}", op)
        for path, item in spec["paths"].items()
        for method, op in item.items()
    }


@pytest.fixture(scope="module")
def operations() -> dict[str, str]:
    """模型工具接口：operationId -> "METHOD /path"。标了 x-agent-tool: "false" 的服务接口不算。"""
    return {name: where for name, (where, op) in _all_operations().items() if op.get("x-agent-tool") != "false"}


def test_every_read_tool_has_an_operation_with_the_same_name_and_path(ds, operations):
    for tool in ds.tools.values():
        if tool.kind != "read":
            continue
        assert tool.name in operations, f"契约里没有 operationId={tool.name} 的接口"
        assert tool.api.split("?")[0] == operations[tool.name], tool.name


def test_contract_has_no_operation_outside_the_tool_catalog(ds, operations):
    assert sorted(operations.keys() - ds.tools.keys()) == []


def test_service_operations_are_exactly_the_memory_endpoints(ds):
    """不是模型工具的接口要显式列出：多出来的（尤其写接口）必须先过人工确认（AGENTS.md），再改这里。"""
    service = {name: where for name, (where, op) in _all_operations().items() if op.get("x-agent-tool") == "false"}
    assert service == {"get_memories": "GET /internal/agent/v1/memories",
                       "write_memories": "POST /internal/agent/v1/memories"}
    assert not service.keys() & ds.tools.keys()


def test_only_service_operations_take_a_request_body():
    for name, (_, op) in _all_operations().items():
        if "requestBody" in op:
            assert op.get("x-agent-tool") == "false", name


def _allows_null(prop: dict) -> bool:
    types = prop.get("type")
    if types == "null" or (isinstance(types, list) and "null" in types):
        return "$ref" not in prop  # $ref 加 type: null 没有值能满足，必须写成 oneOf
    return any(_allows_null(option) for option in prop.get("oneOf", []))


@pytest.mark.parametrize(
    ("schema", "field"),
    [
        ("Position", "lastPrice"),
        ("Position", "unrealizedPnl"),
        ("Quote", "prevClose"),
        ("Quote", "changePct"),
        ("WatchlistItem", "lastPrice"),
        ("DailyBars", "summary"),
    ],
)
def test_fields_that_are_null_without_quotes_allow_null(schema, field):
    """没有行情、没有日 K 时接口返回 null，契约必须允许，否则按契约生成的客户端会解析失败。"""
    spec = yaml.safe_load(CONTRACT.read_text())
    assert _allows_null(spec["components"]["schemas"][schema]["properties"][field]), f"{schema}.{field}"
