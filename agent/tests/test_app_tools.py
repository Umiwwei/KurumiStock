import json

import httpx
import pytest
import respx

from app.auth import CurrentUser
from app.kurumi.client import KurumiClient
from app.tools.registry import ToolExecutor, tool_specs
from tests.conftest import TEST_SERVICE_TOKEN

BASE = "http://kurumi.test"
USER = CurrentUser(1001, "eval_alice", False, "alice-jwt")


def test_agent_exposes_exactly_the_read_tools_of_the_catalog(ds):
    read_tools = {t.name for t in ds.tools.values() if t.kind == "read"}
    assert {s.name for s in tool_specs()} == read_tools


def test_service_operations_are_not_model_tools():
    from app.contract.generated import SERVICE_OPERATIONS

    assert set(SERVICE_OPERATIONS) == {"get_memories", "write_memories", "create_task_grant", "renew_task_grant",
                                       "revoke_task_grant"}
    assert not {s.name for s in tool_specs()} & set(SERVICE_OPERATIONS)


def test_no_tool_lets_the_model_choose_a_user():
    for spec in tool_specs():
        names = {n.lower() for n in spec.parameters.get("properties", {})}
        assert not names & {"userid", "user_id", "user", "username", "token"}, spec.name
        assert spec.parameters.get("additionalProperties") is False, spec.name


def test_optional_parameters_are_plain_types():
    bars = next(s for s in tool_specs() if s.name == "get_daily_bars").parameters
    assert bars["required"] == ["stockNumber"]
    assert bars["properties"]["from"] == {"type": "string", "format": "date",
                                          "description": "开始日期（含），yyyy-MM-dd"}
    assert "title" not in json.dumps(bars)


@pytest.fixture
async def executor():
    async with httpx.AsyncClient(base_url=BASE) as http:
        yield ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN))


@pytest.mark.anyio
@respx.mock
async def test_executes_with_the_jwt_user(executor):
    route = respx.get(f"{BASE}/internal/agent/v1/positions").respond(json={"items": []})
    result = await executor.execute("get_positions", {}, USER)
    assert result.ok and json.loads(result.content) == {"items": []}
    assert route.calls.last.request.headers["Authorization"] == "Bearer alice-jwt"


@pytest.mark.anyio
@respx.mock
async def test_extra_user_argument_is_rejected_before_calling_java(executor):
    route = respx.get(f"{BASE}/internal/agent/v1/positions").respond(json={"items": []})
    result = await executor.execute("get_positions", {"userId": 1002}, USER)
    assert not result.ok and result.error == "invalid_arguments" and not route.called


@pytest.mark.anyio
async def test_invalid_arguments_explain_which_parameter(executor):
    result = await executor.execute("get_realtime_quote", {"stockNumber": "茅台"}, USER)
    assert result.error == "invalid_arguments"
    assert json.loads(result.content)["problems"][0]["param"] == "stockNumber"


@pytest.mark.anyio
async def test_unknown_and_write_tools_are_not_executable(executor):
    # 记忆读写是服务接口（x-agent-tool: false），模型调不到（P3 D2：模型没有写记忆的工具）
    for name in ("place_order", "drop_table", "get_memories", "write_memories"):
        assert (await executor.execute(name, {}, USER)).error == "unknown_tool"


@pytest.mark.anyio
@respx.mock
async def test_java_error_code_is_passed_to_the_model(executor):
    respx.get(f"{BASE}/internal/agent/v1/stocks/999999/quote").respond(
        404, json={"type": "about:blank", "title": "Not Found", "status": 404, "code": "stock_not_found",
                   "detail": "内部细节"})
    result = await executor.execute("get_realtime_quote", {"stockNumber": "999999"}, USER)
    assert json.loads(result.content) == {"error": "stock_not_found"}


def test_case_tool_args_use_the_contract_parameter_names(ds):
    """用例里 tool_args 的参数名必须是契约里的名字（例如 stockNumber），否则断言永远不会匹配。"""
    from app.contract.generated import OPERATIONS

    specs = {s.name: s for s in tool_specs()}
    for case in ds.cases:
        for tool, args in case.expect.tool_args.items():
            if tool in OPERATIONS:
                assert tool in specs, f"{case.id}: 工具 {tool} 在契约里，但不在工具表里"
                params = set(specs[tool].parameters.get("properties", {}))
                assert set(args) <= params, f"{case.id}: {tool} 没有参数 {sorted(set(args) - params)}"


def test_clean_leaves_unusual_any_of_alone():
    from app.tools.registry import _clean

    odd = {"anyOf": [{"type": "null"}, {"type": "null"}]}
    assert _clean(odd) == odd
