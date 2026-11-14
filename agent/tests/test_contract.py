"""工具目录和 Java 生成的内部接口契约（docs/api/agent-internal-v1.yaml）必须对得上。"""

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.contract.generated import OPERATIONS, WRITE_OPERATIONS
from app.tools.registry import tool_specs
from mcp_server.tools import IDENTITY_ARGUMENT_NAMES

CONTRACT = Path(__file__).resolve().parents[2] / "docs/api/agent-internal-v1.yaml"


def _normalize(name: str) -> str:
    return name.lower().replace("_", "").replace("-", "")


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


def test_every_tool_has_an_operation_with_the_same_name_and_path(ds, operations):
    for tool in ds.tools.values():
        assert tool.name in operations, f"契约里没有 operationId={tool.name} 的接口"
        assert tool.api.split("?")[0] == operations[tool.name], tool.name


def test_tool_kind_matches_contract(ds):
    """工具目录的 kind 和契约的 x-agent-tool 必须一致：标错了写工具就可能进 MCP。"""
    ops = _all_operations()
    for tool in ds.tools.values():
        flag = ops[tool.name][1].get("x-agent-tool", "true")
        assert (tool.kind == "write") == (flag == "write"), tool.name


def test_write_tools_are_exactly_the_pending_action_endpoints():
    """写工具要显式列出：多出来的必须先过人工确认（AGENTS.md），再改这里。"""
    writes = {name: where for name, (where, op) in _all_operations().items() if op.get("x-agent-tool") == "write"}
    prefix = "POST /internal/agent/v1/pending-actions"
    assert writes == {"place_order": f"{prefix}/orders",
                      "cancel_order": f"{prefix}/order-cancellations",
                      "add_to_watchlist": f"{prefix}/watchlist-additions",
                      "remove_from_watchlist": f"{prefix}/watchlist-removals"}


def test_write_tools_only_take_business_args():
    """模型看到的参数就是请求体字段，不能出现身份或凭据；幂等键在请求头里，由代码填写。"""
    spec = yaml.safe_load(CONTRACT.read_text())
    for name, (_, op) in _all_operations().items():
        if op.get("x-agent-tool") != "write":
            continue
        ref = op["requestBody"]["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]
        fields = {_normalize(f) for f in spec["components"]["schemas"][ref]["properties"]}
        assert not fields & IDENTITY_ARGUMENT_NAMES, name
        assert {p["in"] for p in op["parameters"]} == {"header"}, name
        assert any(p["name"] == "Idempotency-Key" and p["required"] for p in op["parameters"]), name


def test_write_bodies_reject_unknown_fields():
    """模型多传 userId 要报错，不能被静默忽略。"""
    with pytest.raises(ValidationError):
        WRITE_OPERATIONS["place_order"].body.model_validate(
            {"stockNumber": "000001", "side": "buy", "quantity": 100, "userId": 2})
    body = WRITE_OPERATIONS["place_order"].body
    assert body.model_validate({"stockNumber": "000001", "side": "buy", "quantity": 100}).limitPrice is None


def test_write_tools_are_not_read_tools():
    """写工具不进 OPERATIONS：MCP 和只读工具表都从 OPERATIONS 来。"""
    assert not WRITE_OPERATIONS.keys() & OPERATIONS.keys()
    assert not WRITE_OPERATIONS.keys() & {spec.name for spec in tool_specs()}


def test_contract_has_no_operation_outside_the_tool_catalog(ds, operations):
    assert sorted(operations.keys() - ds.tools.keys()) == []


def test_service_operations_are_exactly_memory_and_task_grant_endpoints(ds):
    """不是模型工具的接口要显式列出：多出来的（尤其写接口）必须先过人工确认（AGENTS.md），再改这里。"""
    service = {name: where for name, (where, op) in _all_operations().items() if op.get("x-agent-tool") == "false"}
    assert service == {"get_memories": "GET /internal/agent/v1/memories",
                       "write_memories": "POST /internal/agent/v1/memories",
                       # 任务级授权（ADR 0029）：只发令牌、管授权，不读写业务数据
                       "create_task_grant": "POST /internal/agent/task-grants",
                       "renew_task_grant": "POST /internal/agent/task-grants/{grantId}/renew",
                       "revoke_task_grant": "DELETE /internal/agent/task-grants/{grantId}"}
    assert not service.keys() & ds.tools.keys()


def test_read_tools_take_no_request_body():
    for name, (_, op) in _all_operations().items():
        if "requestBody" in op:
            assert op.get("x-agent-tool") in ("false", "write"), name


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
