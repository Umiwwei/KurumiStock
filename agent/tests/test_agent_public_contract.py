"""Agent 对外接口契约（docs/api/agent-public-v1.yaml）和实现的一致性测试。

契约是手写的，改接口先改契约；这里用真实 FastAPI 应用 + 假模型（不调真实模型、不连数据库）把两边对上：

1. 契约本身：合法的 OpenAPI 3.1 文档、`$ref` 都能解析、没有没人引用的组件、SSE 扩展字段自洽；
2. 契约和路由、请求体模型一致（多一个接口、少一个参数都会失败）；
3. 契约声明的错误码集合和代码里实际能返回的错误码一致（有一边多出来就失败）；
4. 每一个声明的响应（接口 × 状态码 × 错误码）都真的触发过一次，并且响应头和响应体符合契约；
5. 每一种 SSE 事件和每一个 SSE 终结错误码都真的产生过，data 符合契约里的 schema，流的结构（首条、id 行、终结事件、
   心跳、重连）符合 `x-sse-events`。

校验用 jsonschema（mcp 的依赖，已经在锁文件里，没有新增依赖）：OpenAPI 3.1 的 schema 就是 JSON Schema 2020-12。
没有引入 openapi-spec-validator，文档结构只检查本仓库用到的部分。
"""

from __future__ import annotations

import ast
import json
import re
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import yaml
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import ValidationError

from app.api import ChatRequest, ClientTimingRequest
from app.api import router as api_router
from app.budget import MonthlyBudget, Prices
from app.main import create_app
from app.model import ModelError, ModelResponse, ModelUsage, TextDelta
from app.quota import QuotaConfig
from app.sse import PING, format_sse, sse_with_id
from app.task_api import TaskRequest, _snapshot_payload
from app.task_api import router as task_router
from tests.conftest import FakeModel, make_token, reply

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "docs/api/agent-public-v1.yaml"
APP_DIR = ROOT / "agent/app"
SPEC: dict[str, Any] = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
HTTP_METHODS = ("get", "post", "put", "patch", "delete")

CHAT = "POST /v1/chat"
DELETE_CONVERSATION = "DELETE /v1/conversations/{conversationId}"
QUOTA = "GET /v1/quota"
BUDGET = "GET /v1/budget"
TIMING = "POST /v1/telemetry/client-timing"
CREATE_TASK = "POST /v1/tasks"
LIST_TASKS = "GET /v1/tasks"
GET_TASK = "GET /v1/tasks/{taskId}"
CANCEL_TASK = "DELETE /v1/tasks/{taskId}"
TASK_EVENTS = "GET /v1/tasks/{taskId}/events"

USER_ID = 1001
POSITIONS = {"items": [{"stockNumber": "000001", "stockName": "平安银行", "quantity": 1000, "costPrice": 10.5,
                        "costValue": 10500, "lastPrice": 11.2, "marketValue": 11200, "priceTime": None,
                        "unrealizedPnl": 700, "unrealizedPnlPct": 6.67}]}
BUY = {"stockNumber": "000001", "side": "buy", "quantity": 100}


# ---- 读契约 ----

def pointer(ref: str) -> Any:
    assert ref.startswith("#/"), f"只支持文档内引用：{ref}"
    node: Any = SPEC
    for part in ref[2:].split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


def resolve(node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        node = pointer(node["$ref"])
    return node


def operations() -> list[tuple[str, dict[str, Any]]]:
    return [(f"{method.upper()} {path}", operation) for path, item in SPEC["paths"].items()
            for method, operation in item.items() if method in HTTP_METHODS]


def operation(key: str) -> dict[str, Any]:
    method, path = key.split(" ", 1)
    return SPEC["paths"][path][method.lower()]


def schema_errors(schema: dict[str, Any], instance: Any) -> list[str]:
    """按契约里的 schema 校验。把 components 挂在根上，`#/components/schemas/...` 就能解析。"""
    wrapper = {"allOf": [schema], "components": SPEC["components"]}
    return sorted(error.message for error in Draft202012Validator(wrapper).iter_errors(instance))


def schema_codes(schema: dict[str, Any]) -> set[str] | None:
    code = resolve(schema).get("properties", {}).get("code")
    return set(code["enum"]) if code and "enum" in code else None


def declared_triples() -> set[tuple[str, int, str | None]]:
    """契约声明的所有响应：(接口, 状态码, 错误码)，没有错误码的写 None。"""
    out: set[tuple[str, int, str | None]] = set()
    for key, op in operations():
        for status, response in op["responses"].items():
            body = resolve(response).get("content", {}).get("application/json")
            codes = schema_codes(body["schema"]) if body else None
            out |= {(key, int(status), code) for code in codes} if codes else {(key, int(status), None)}
    return out


def sse_extension(key: str) -> dict[str, Any]:
    return operation(key)["x-sse-events"]


def sse_error_codes() -> set[str]:
    return set(SPEC["components"]["schemas"]["ErrorEventData"]["properties"]["code"]["enum"])


# ---- 1. 契约本身 ----

def test_contract_is_an_openapi_31_document():
    assert SPEC["openapi"] == "3.1.0"
    assert SPEC["info"]["title"] and SPEC["info"]["version"] == "v1"
    assert SPEC["security"] == [{"bearerAuth": []}]
    scheme = SPEC["components"]["securitySchemes"]["bearerAuth"]
    assert (scheme["type"], scheme["scheme"], scheme["bearerFormat"]) == ("http", "bearer", "JWT")
    tags = {tag["name"] for tag in SPEC["tags"]}
    ids = []
    for key, op in operations():
        ids.append(op["operationId"])
        assert op["summary"] and op["description"] and op["responses"], key
        assert set(op["tags"]) <= tags, key
        parameters = [resolve(p) for p in op.get("parameters", [])]
        path_names = {p["name"] for p in parameters if p["in"] == "path"}
        assert path_names == set(re.findall(r"{(\w+)}", key.split(" ", 1)[1])), key
        assert all(p["in"] in ("path", "query", "header") for p in parameters), key
        assert all(p["required"] is True for p in parameters if p["in"] == "path"), key
        for status, response in op["responses"].items():
            assert status.isdigit() and resolve(response)["description"], (key, status)
        if "requestBody" in op:
            assert op["requestBody"]["content"]["application/json"]["schema"], key
    assert len(ids) == len(set(ids)), "operationId 不能重复"
    for name, schema in SPEC["components"]["schemas"].items():
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise AssertionError(f"components/schemas/{name} 不是合法的 JSON Schema：{exc.message}") from exc


def _refs(node: Any) -> list[str]:
    if isinstance(node, dict):
        found = [node["$ref"]] if isinstance(node.get("$ref"), str) else []
        return found + [ref for key, value in node.items() if key != "$ref" for ref in _refs(value)]
    if isinstance(node, list):
        return [ref for item in node for ref in _refs(item)]
    return []


def test_every_ref_resolves_and_no_component_is_dead():
    refs = _refs(SPEC)
    for ref in refs:
        pointer(ref)  # 解析不了会抛 KeyError
    for section in ("schemas", "responses", "parameters", "headers"):
        for name in SPEC["components"][section]:
            assert f"#/components/{section}/{name}" in refs, f"components/{section}/{name} 没有被引用"
    assert set(SPEC["components"]["securitySchemes"]) == {"bearerAuth"}


def test_sse_extension_is_consistent_with_the_event_stream_responses():
    for key, op in operations():
        streams = "text/event-stream" in resolve(op["responses"].get("200", {"description": ""})).get("content", {})
        assert ("x-sse-events" in op) is streams, key
        if not streams:
            continue
        ext = op["x-sse-events"]
        events = ext["events"]
        for name, ref in events.items():
            assert re.fullmatch(r"[a-z_]+", name), name
            assert resolve(ref)["type"] == "object", (key, name)
            assert "$ref" in ref, f"{key} 的事件 {name} 要引用 components/schemas 里的独立 schema"
        assert ext["first"] in events and set(ext["terminal"]) <= set(events), key
        assert isinstance(ext["id"]["present"], bool), key
        assert (ext["heartbeat"] is None) or ext["heartbeat"]["frame"].startswith(":"), key
        assert ext["order"].strip(), key


def test_heartbeat_frame_in_contract_is_what_the_server_sends():
    assert sse_extension(TASK_EVENTS)["heartbeat"]["frame"] + "\n\n" == PING


# ---- 2. 契约和路由、请求体模型 ----

def test_contract_paths_methods_and_parameters_match_registered_routes():
    # 新版 FastAPI 的 app.routes 把 include_router 包了一层，直接读 main.py 挂上去的两个路由器
    routes = {}
    for router in (api_router, task_router):
        for route in router.routes:
            assert isinstance(route, APIRoute)
            for method in route.methods - {"HEAD", "OPTIONS"}:
                routes[(method, re.sub(r"{[^}]+}", "{}", route.path))] = route
    declared = {(key.split(" ", 1)[0], re.sub(r"{[^}]+}", "{}", key.split(" ", 1)[1])): op for key, op in operations()}
    assert set(routes) == set(declared), "路由和契约里的 (方法, 路径) 对不上"
    for pair, route in routes.items():
        parameters = [resolve(p) for p in declared[pair].get("parameters", [])]
        contract_query = {p["name"] for p in parameters if p["in"] == "query"}
        # traceparent 由中间件处理，不是路由参数
        contract_headers = {p["name"] for p in parameters if p["in"] == "header"} - {"traceparent"}
        assert {p.alias for p in route.dependant.query_params} == contract_query, pair
        assert {p.alias for p in route.dependant.header_params} == contract_headers, pair
    assert {s["name"] for s in [resolve(p) for p in operation(LIST_TASKS)["parameters"]] if s["in"] == "query"} \
        == {"status", "limit", "cursor"}


@pytest.mark.parametrize("name, model, cases", [
    ("ChatRequest", ChatRequest, [
        ({"message": "hi"}, True), ({"message": "x" * 2000}, True),
        ({"message": "hi", "conversationId": "a" * 32}, True),
        ({"message": "hi", "conversationId": None}, True), ({"message": ""}, False), ({"message": "x" * 2001}, False),
        ({}, False), ({"message": "hi", "userId": 1}, False), ({"message": "hi", "conversationId": "../x"}, False),
        ({"message": "hi", "conversationId": "A" * 32}, False), ({"message": 1}, False)]),
    ("TaskRequest", TaskRequest, [
        ({"message": "hi"}, True), ({"message": "x" * 2000}, True),
        ({"message": "hi", "conversationId": "0" * 32}, True),
        ({"message": ""}, False), ({"message": "x" * 2001}, False), ({"message": "hi", "userId": 1}, False),
        ({"message": "hi", "conversationId": "xyz"}, False)]),
    ("ClientTimingRequest", ClientTimingRequest, [
        ({"firstDeltaMs": 0}, True), ({"firstDeltaMs": 12.5}, True), ({"firstDeltaMs": 600000}, True),
        ({"firstDeltaMs": -1}, False), ({"firstDeltaMs": 600001}, False), ({"firstDeltaMs": "12"}, False),
        ({"firstDeltaMs": True}, False), ({}, False), ({"firstDeltaMs": 1, "userId": 2}, False)]),
])
def test_request_schemas_accept_and_reject_what_the_models_do(name, model, cases):
    # 全空白的 message 不在用例里：模型先去空白再校验，JSON Schema 描述不了这一步（契约的 description 里写了）
    schema = SPEC["components"]["schemas"][name]
    for body, accepted in cases:
        try:
            model.model_validate_json(json.dumps(body))
            model_accepts = True
        except ValidationError:
            model_accepts = False
        assert model_accepts is accepted, ("测试用例和实现不一致", body)
        assert (not schema_errors(schema, body)) is accepted, ("契约和实现不一致", body)


# ---- 3. 错误码集合：契约 vs 代码 ----

SNAKE = re.compile(r"^[a-z][a-z_]*$")


def _trees() -> dict[str, ast.Module]:
    return {str(path.relative_to(APP_DIR)): ast.parse(path.read_text(encoding="utf-8"))
            for path in APP_DIR.rglob("*.py")}


def _constants(trees: dict[str, ast.Module]) -> dict[str, set[str]]:
    """所有模块顶层的 `NAME = "snake_case"`：错误码都先定义成常量再引用。"""
    constants: dict[str, set[str]] = {}
    for tree in trees.values():
        for node in tree.body:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                    and SNAKE.match(node.value.value)):
                constants.setdefault(node.targets[0].id, set()).add(node.value.value)
    return constants


def _values(node: ast.expr | None, constants: dict[str, set[str]]) -> set[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Name):
        return set(constants.get(node.id, ()))
    return set()


def _call_name(call: ast.Call) -> str | None:
    func = call.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None


def _calls(tree: ast.AST, *names: str) -> list[ast.Call]:
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call) and _call_name(node) in names]


def _dicts_with_code(tree: ast.AST) -> list[tuple[dict[str, ast.expr], ast.expr]]:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys = {key.value: value for key, value in zip(node.keys, node.values, strict=True)
                    if isinstance(key, ast.Constant) and isinstance(key.value, str)}
            if "code" in keys:
                out.append((keys, keys["code"]))
    return out


def http_codes_in_source() -> tuple[set[str], set[str]]:
    """HTTP 响应体里能出现的错误码，以及 TaskRejected 里没有映射成 HTTP 响应的码（应该为空）。

    来源（错误码都集中在这几处）：
    - api.py / task_api.py / admission.py / auth.py 里的 `{"code": ...}` 字面量（含 HTTPException 的 detail）；
    - task_api.py 的 `_code_error(状态码, 错误码)`；
    - admission.py 里「错误码 → 状态码」的映射表；
    - `Rejection(错误码, 重试秒数)`（配额、预算、熔断的准入拒绝）；
    - `TaskRejected(错误码)`：任务注册表和交互日志拒绝创建任务 / 订阅。
    """
    trees = _trees()
    constants = _constants(trees)
    codes: set[str] = set()
    mapped: set[str] = set()
    for name in ("api.py", "task_api.py", "admission.py", "auth.py"):
        tree = trees[name]
        for _, value in _dicts_with_code(tree):
            codes |= _values(value, constants)
        for call in _calls(tree, "_code_error"):
            codes |= _values(call.args[1], constants)
        if name == "admission.py":
            for node in ast.walk(tree):
                if isinstance(node, ast.Dict) and node.values and all(
                        isinstance(v, ast.Constant) and isinstance(v.value, int) for v in node.values):
                    mapped |= {k.value for k in node.keys if isinstance(k, ast.Constant)}
    for tree in trees.values():
        for call in _calls(tree, "Rejection"):
            codes |= _values(call.args[0], constants)
    rejected = {code for call in _calls(trees["tasks.py"], "TaskRejected") if call.args
                for code in _values(call.args[0], constants)}
    # 交互日志在数据库里检查幂等键、会话互斥和活动任务数，用 ValueError(错误码) 回报，再由注册表转成 TaskRejected
    rejected |= {code for call in _calls(trees["journal.py"], "ValueError") if call.args
                 for code in _values(call.args[0], constants)}
    # 订阅事件流的名额不够时由 task_api 直接把 exc.code 当响应体：只有 open_stream 抛出的码走这条路
    streams = {code for node in ast.walk(trees["tasks.py"]) if isinstance(node, ast.FunctionDef)
               and node.name == "open_stream" for call in _calls(node, "TaskRejected")
               for code in _values(call.args[0], constants)}
    codes |= rejected
    return codes, rejected - mapped - streams


def sse_codes_in_source() -> set[str]:
    """`error` 事件的 code 的来源：runner / tasks 里构造的 error 事件、任务限额异常、取消和身份过期异常、预算拒绝。"""
    trees = _trees()
    constants = _constants(trees)
    codes: set[str] = set()
    for name in ("runner.py", "tasks.py"):
        for keys, value in _dicts_with_code(trees[name]):
            if _values(keys.get("type"), constants) == {"error"} or (
                    isinstance(keys.get("type"), ast.Constant) and keys["type"].value == "error"):
                codes |= _values(value, constants)
    turn = trees["graph/turn.py"]
    for call in _calls(turn, "TaskLimitExceeded"):
        codes |= _values(call.args[0], constants)
    for node in ast.walk(turn):
        if isinstance(node, ast.ClassDef):
            for statement in node.body:
                if (isinstance(statement, ast.Assign) and isinstance(statement.targets[0], ast.Name)
                        and statement.targets[0].id == "code"):
                    codes |= _values(statement.value, constants)
    for call in _calls(trees["tasks.py"], "_afinish_failed", "_finish_failed"):
        codes |= _values(call.args[1], constants)
    # 预算在这一轮中途用尽：BudgetedModel 抛 BudgetExhausted(拒绝里的错误码)
    for call in _calls(trees["budget.py"], "Rejection"):
        codes |= _values(call.args[0], constants)
    return codes


def test_http_error_codes_in_contract_are_exactly_the_ones_the_code_returns():
    declared = {code for _, _, code in declared_triples() if code}
    in_source, unmapped = http_codes_in_source()
    assert not unmapped, f"TaskRejected 的错误码没有映射成 HTTP 响应（会变成 500）：{unmapped}"
    assert in_source - declared == set(), f"代码里有、契约没声明的错误码：{in_source - declared}"
    assert declared - in_source == set(), f"契约声明了、代码里找不到的错误码：{declared - in_source}"


def test_sse_error_codes_in_contract_are_exactly_the_ones_the_code_emits():
    in_source, declared = sse_codes_in_source(), sse_error_codes()
    assert in_source - declared == set(), f"代码里有、契约没声明的 error 事件错误码：{in_source - declared}"
    assert declared - in_source == set(), f"契约声明了、代码里找不到的 error 事件错误码：{declared - in_source}"


# ---- 4. HTTP 响应：逐个声明的响应都触发一次 ----

COVERED: set[tuple[str, int, str | None]] = set()


def covers(*triples: tuple[str, int, str | None]) -> set[tuple[str, int, str | None]]:
    """登记一个测试负责的响应；`test_every_declared_response_is_exercised` 要求登记的并集等于契约声明的全部。"""
    COVERED.update(triples)
    return set(triples)


class Exercise:
    """校验响应符合契约并记下 (接口, 状态码, 错误码)；测试结束时必须正好覆盖登记的那些。"""

    def __init__(self) -> None:
        self.seen: set[tuple[str, int, str | None]] = set()

    def check(self, key: str, response: httpx.Response) -> httpx.Response:
        responses = operation(key)["responses"]
        status = str(response.status_code)
        assert status in responses, f"{key} 返回了契约没声明的状态码 {status}：{response.text[:300]}"
        declared = resolve(responses[status])
        assert "x-trace-id" in response.headers, f"{key} {status} 没有 X-Trace-Id"
        for name, header in declared.get("headers", {}).items():
            header = resolve(header)
            if header.get("required"):
                assert name in response.headers, f"{key} {status} 缺少响应头 {name}"
            if name in response.headers and "schema" in header:
                assert not schema_errors(header["schema"], response.headers[name]), (key, name)
        content = declared.get("content")
        code = None
        if content is None:
            assert response.content == b"", f"{key} {status} 契约里没有响应体，实际有：{response.text[:200]}"
        elif "application/json" in content:
            assert response.headers["content-type"].startswith("application/json"), (key, status)
            body = response.json()
            assert schema_errors(content["application/json"]["schema"], body) == [], (key, status, body)
            code = body.get("code") if isinstance(body, dict) else None
        else:
            assert response.headers["content-type"].startswith("text/event-stream"), (key, status)
        self.seen.add((key, response.status_code, code))
        return response

    def assert_exercised(self, expected: set[tuple[str, int, str | None]]) -> None:
        assert self.seen - expected == set(), f"多触发了没有登记的响应：{self.seen - expected}"
        assert expected - self.seen == set(), f"登记了但没有触发的响应：{expected - self.seen}"


def auth(user_id: int = USER_ID, **kwargs: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(user_id, **kwargs)}"}


def make_java(on_positions=None):
    def java(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/positions"):
            if on_positions is not None:
                on_positions()
            return httpx.Response(200, json=POSITIONS)
        if "/pending-actions/" in request.url.path:
            return httpx.Response(200, json={"id": "action-1", "actionType": "place_order", "status": "pending",
                                             "expiresAt": "2026-11-04T10:00:00+08:00"})
        return httpx.Response(200, json={"items": []})

    return java


def make_client(settings, *script, model=None, quota=None, monthly_budget=None, java=None, **updates) -> TestClient:
    updates.setdefault("tasks_enabled", True)
    app = create_app(settings.model_copy(update=updates), transport=httpx.MockTransport(java or make_java()),
                     model=model or FakeModel(*script), quota=quota, monthly_budget=monthly_budget)
    return TestClient(app)


class SlowDeltaModel:
    """每个 delta 之间 sleep 的模型：任务会持续一段时间，用来测并发、取消、心跳和超时。"""

    name = "slow-delta-model"

    def __init__(self, chunks, delay: float):
        self.chunks, self.delay = list(chunks), delay

    async def stream(self, messages, tools, max_tokens):
        import asyncio

        for chunk in self.chunks:
            await asyncio.sleep(self.delay)
            yield TextDelta(chunk)
        yield ModelResponse("".join(self.chunks), [], ModelUsage(10, 5, 0), "stop")


class DelayedModel:
    """先 sleep 再交给 FakeModel 回复：把第一次模型调用卡到令牌过期之后。"""

    name = "delayed-model"

    def __init__(self, delay: float, *script):
        self.delay, self.inner = delay, FakeModel(*script)

    async def stream(self, messages, tools, max_tokens):
        import asyncio

        await asyncio.sleep(self.delay)
        async for event in self.inner.stream(messages, tools, max_tokens):
            yield event


def spent_budget(kind: str) -> MonthlyBudget:
    """一个已经用完的预算：每个 token ¥1000，花 100 个 token = ¥10 万，超过日限额；月上限 50 时连月额度也超了。"""
    budget = fresh_budget(kind)
    budget.charge(ModelUsage(input_tokens=100))
    return budget


def fresh_budget(kind: str) -> MonthlyBudget:
    monthly = Decimal(50) if kind == "monthly" else Decimal(1_000_000)
    return MonthlyBudget(monthly, Prices(Decimal(1_000_000_000), Decimal(0), Decimal(0)), None)


def wait_status(client: TestClient, task_id: str, statuses: set[str], *, headers=None, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        response = client.get(f"/v1/tasks/{task_id}", headers=headers or auth())
        assert response.status_code == 200, response.text
        last = response.json()
        if last["status"] in statuses:
            return last
        time.sleep(0.02)
    raise AssertionError(f"等待任务状态超时：{last}")


def finished_task(client: TestClient, message: str = "你好", **extra: Any) -> str:
    created = client.post("/v1/tasks", json={"message": message, **extra}, headers=auth())
    assert created.status_code == 202, created.text
    task_id = created.json()["taskId"]
    wait_status(client, task_id, {"completed", "failed", "cancelled"})
    return task_id


def admission_cases(settings, ex: Exercise, key: str, send) -> None:
    """准入检查（熔断 → 预算 → 频率 → 日额度）在 /v1/chat 和 POST /v1/tasks 上完全一致，两个接口各跑一遍。"""
    with make_client(settings, reply("答"), quota=QuotaConfig(requests_per_minute=1)) as c:
        send(c)
        limited = ex.check(key, send(c))
        assert limited.status_code == 429 and limited.json() == {"code": "rate_limited"}
    with make_client(settings, reply("答"), quota=QuotaConfig(daily_tokens_user=1)) as c:
        c.app.state.budget.charge(USER_ID, 10)
        over = ex.check(key, send(c))
        assert over.status_code == 429 and over.json() == {"code": "daily_quota_exceeded"}
    with make_client(settings, reply("答")) as c:
        c.app.state.breaker.trip()
        assert ex.check(key, send(c)).json() == {"code": "agent_unavailable"}
    for kind in ("monthly", "daily"):
        with make_client(settings, reply("答"), monthly_budget=spent_budget(kind)) as c:
            assert ex.check(key, send(c)).json() == {"code": f"budget_{kind}_exhausted"}


def chat_send(client: TestClient, body: dict | None = None, headers: dict | None = None) -> httpx.Response:
    return client.post("/v1/chat", json=body or {"message": "你好"}, headers=auth() if headers is None else headers)


def task_send(client: TestClient, body: dict | None = None, headers: dict | None = None) -> httpx.Response:
    return client.post("/v1/tasks", json=body or {"message": "你好"}, headers=auth() if headers is None else headers)


CHAT_RESPONSES = covers(
    (CHAT, 200, None), (CHAT, 401, "unauthenticated"), (CHAT, 409, "conversation_busy"), (CHAT, 422, None),
    (CHAT, 429, "rate_limited"), (CHAT, 429, "daily_quota_exceeded"), (CHAT, 429, "task_limit_exceeded"),
    (CHAT, 503, "agent_unavailable"), (CHAT, 503, "budget_daily_exhausted"), (CHAT, 503, "budget_monthly_exhausted"))


def test_chat_responses_match_contract(settings):
    ex = Exercise()
    with make_client(settings, reply("你好")) as c:
        assert ex.check(CHAT, chat_send(c)).status_code == 200
        ex.check(CHAT, chat_send(c, headers={}))
        ex.check(CHAT, chat_send(c, {"message": ""}))
    with make_client(settings, model=SlowDeltaModel(["慢"] * 30, 0.2), task_max_per_user=1) as c:
        conversation = "a" * 32
        assert task_send(c, {"message": "长任务", "conversationId": conversation}).status_code == 202
        busy = ex.check(CHAT, chat_send(c, {"message": "同一会话", "conversationId": conversation}))
        assert busy.json() == {"code": "conversation_busy"}
        full = ex.check(CHAT, chat_send(c, {"message": "另一个会话"}))
        assert full.json() == {"code": "task_limit_exceeded"} and full.headers["Retry-After"] == "60"
    admission_cases(settings, ex, CHAT, chat_send)
    ex.assert_exercised(CHAT_RESPONSES)


CREATE_TASK_RESPONSES = covers(
    (CREATE_TASK, 202, None), (CREATE_TASK, 400, "invalid_idempotency_key"), (CREATE_TASK, 401, "unauthenticated"),
    (CREATE_TASK, 404, "tasks_disabled"), (CREATE_TASK, 409, "conversation_busy"),
    (CREATE_TASK, 409, "idempotency_conflict"), (CREATE_TASK, 422, None), (CREATE_TASK, 429, "rate_limited"),
    (CREATE_TASK, 429, "daily_quota_exceeded"), (CREATE_TASK, 429, "task_limit_exceeded"),
    (CREATE_TASK, 503, "agent_unavailable"), (CREATE_TASK, 503, "budget_daily_exhausted"),
    (CREATE_TASK, 503, "budget_monthly_exhausted"))


def test_create_task_responses_match_contract(settings):
    ex = Exercise()
    with make_client(settings, reply("答"), reply("答")) as c:
        assert ex.check(CREATE_TASK, task_send(c)).status_code == 202
        ex.check(CREATE_TASK, task_send(c, headers={}))
        ex.check(CREATE_TASK, task_send(c, {"message": "x" * 2001}))
        too_long = {**auth(), "Idempotency-Key": "k" * 129}
        ex.check(CREATE_TASK, task_send(c, headers=too_long))
        first = task_send(c, headers={**auth(), "Idempotency-Key": "key-1"})
        conflict = ex.check(CREATE_TASK, task_send(c, {"message": "换了内容"}, {**auth(), "Idempotency-Key": "key-1"}))
        assert first.status_code == 202 and conflict.json() == {"code": "idempotency_conflict"}
    with make_client(settings, model=SlowDeltaModel(["慢"] * 30, 0.2), task_max_per_user=1) as c:
        conversation = "b" * 32
        assert task_send(c, {"message": "长任务", "conversationId": conversation}).status_code == 202
        busy = ex.check(CREATE_TASK, task_send(c, {"message": "同一会话", "conversationId": conversation}))
        assert busy.json() == {"code": "conversation_busy"}
        full = ex.check(CREATE_TASK, task_send(c, {"message": "另一个会话"}))
        assert full.json() == {"code": "task_limit_exceeded"} and full.headers["Retry-After"] == "60"
    with make_client(settings, reply("答"), tasks_enabled=False) as c:
        assert ex.check(CREATE_TASK, task_send(c)).json() == {"code": "tasks_disabled"}
    admission_cases(settings, ex, CREATE_TASK, task_send)
    ex.assert_exercised(CREATE_TASK_RESPONSES)


LIST_TASKS_RESPONSES = covers(
    (LIST_TASKS, 200, None), (LIST_TASKS, 400, "invalid_status"), (LIST_TASKS, 400, "invalid_cursor"),
    (LIST_TASKS, 401, "unauthenticated"), (LIST_TASKS, 404, "tasks_disabled"), (LIST_TASKS, 422, None))


def test_list_tasks_responses_match_contract(settings):
    ex = Exercise()
    with make_client(settings, reply("答"), reply("答")) as c:
        finished_task(c, "第一个", conversationId="1" * 32)
        finished_task(c, "第二个", conversationId="2" * 32)
        page = ex.check(LIST_TASKS, c.get("/v1/tasks", params={"status": "all", "limit": 1}, headers=auth())).json()
        assert len(page["items"]) == 1 and page["nextCursor"]
        second = ex.check(LIST_TASKS, c.get("/v1/tasks", params={"status": "completed", "cursor": page["nextCursor"]},
                                            headers=auth())).json()
        assert len(second["items"]) == 1 and second["nextCursor"] is None
        ex.check(LIST_TASKS, c.get("/v1/tasks?status=bogus", headers=auth()))
        ex.check(LIST_TASKS, c.get("/v1/tasks?cursor=bogus", headers=auth()))
        ex.check(LIST_TASKS, c.get("/v1/tasks"))
        ex.check(LIST_TASKS, c.get("/v1/tasks?limit=0", headers=auth()))
    with make_client(settings, tasks_enabled=False) as c:
        ex.check(LIST_TASKS, c.get("/v1/tasks", headers=auth()))
    ex.assert_exercised(LIST_TASKS_RESPONSES)


GET_TASK_RESPONSES = covers(
    (GET_TASK, 200, None), (GET_TASK, 401, "unauthenticated"), (GET_TASK, 404, "tasks_disabled"),
    (GET_TASK, 404, "task_not_found"))


def test_get_task_responses_match_contract(settings):
    ex = Exercise()
    with make_client(settings, reply("", ("get_positions", {})), reply("浮盈 700 元。")) as c:
        task_id = finished_task(c)
        snapshot = ex.check(GET_TASK, c.get(f"/v1/tasks/{task_id}", headers=auth())).json()
        assert snapshot["status"] == "completed" and snapshot["stop"] == "answered"
        ex.check(GET_TASK, c.get(f"/v1/tasks/{task_id}"))
        # 别人的任务和不存在的任务一样
        other = ex.check(GET_TASK, c.get(f"/v1/tasks/{task_id}", headers=auth(1002)))
        assert other.json() == {"code": "task_not_found"}
        ex.check(GET_TASK, c.get("/v1/tasks/not-a-task-id", headers=auth()))
    with make_client(settings, tasks_enabled=False) as c:
        ex.check(GET_TASK, c.get(f"/v1/tasks/{'0' * 32}", headers=auth()))
    ex.assert_exercised(GET_TASK_RESPONSES)


CANCEL_TASK_RESPONSES = covers(
    (CANCEL_TASK, 200, None), (CANCEL_TASK, 202, None), (CANCEL_TASK, 401, "unauthenticated"),
    (CANCEL_TASK, 404, "tasks_disabled"), (CANCEL_TASK, 404, "task_not_found"),
    (CANCEL_TASK, 409, "task_not_cancellable"))


def test_cancel_task_responses_match_contract(settings):
    ex = Exercise()
    with make_client(settings, model=SlowDeltaModel(["慢"] * 30, 0.2)) as c:
        task_id = task_send(c, {"message": "长任务"}).json()["taskId"]
        wait_status(c, task_id, {"running"})
        accepted = ex.check(CANCEL_TASK, c.delete(f"/v1/tasks/{task_id}", headers=auth()))
        assert accepted.status_code == 202 and accepted.json() == {"taskId": task_id, "status": "cancelling"}
        wait_status(c, task_id, {"cancelled"}, timeout=2.0)
        again = ex.check(CANCEL_TASK, c.delete(f"/v1/tasks/{task_id}", headers=auth()))
        assert again.status_code == 200 and again.json() == {"taskId": task_id, "status": "cancelled"}
        ex.check(CANCEL_TASK, c.delete(f"/v1/tasks/{task_id}"))
        ex.check(CANCEL_TASK, c.delete(f"/v1/tasks/{task_id}", headers=auth(1002)))
    with make_client(settings, reply("答")) as c:
        done = finished_task(c)
        conflict = ex.check(CANCEL_TASK, c.delete(f"/v1/tasks/{done}", headers=auth()))
        assert conflict.json() == {"code": "task_not_cancellable"}
    with make_client(settings, tasks_enabled=False) as c:
        ex.check(CANCEL_TASK, c.delete(f"/v1/tasks/{'0' * 32}", headers=auth()))
    ex.assert_exercised(CANCEL_TASK_RESPONSES)


TASK_EVENTS_RESPONSES = covers(
    (TASK_EVENTS, 200, None), (TASK_EVENTS, 401, "unauthenticated"), (TASK_EVENTS, 404, "tasks_disabled"),
    (TASK_EVENTS, 404, "task_not_found"), (TASK_EVENTS, 429, "too_many_streams"))


def test_task_events_responses_match_contract(settings):
    ex = Exercise()
    with make_client(settings, reply("答")) as c:
        task_id = finished_task(c)
        replay = ex.check(TASK_EVENTS, c.get(f"/v1/tasks/{task_id}/events", headers=auth()))
        check_stream(TASK_EVENTS, *parse_sse(replay.text))
        ex.check(TASK_EVENTS, c.get(f"/v1/tasks/{task_id}/events"))
        ex.check(TASK_EVENTS, c.get(f"/v1/tasks/{task_id}/events", headers=auth(1002)))
    with make_client(settings, model=SlowDeltaModel(["慢"] * 30, 0.2), task_sse_max_per_user=1) as c:
        task_id = task_send(c, {"message": "长任务"}).json()["taskId"]
        wait_status(c, task_id, {"running"})
        with c.stream("GET", f"/v1/tasks/{task_id}/events", headers=auth()) as first:
            assert first.status_code == 200
            reader = iter_items(first.iter_lines())  # 要保持引用：迭代器被回收会关掉流
            assert next(reader)["event"] == "snapshot"
            blocked = ex.check(TASK_EVENTS, c.get(f"/v1/tasks/{task_id}/events", headers=auth()))
            assert blocked.json() == {"code": "too_many_streams"}
    with make_client(settings, tasks_enabled=False) as c:
        ex.check(TASK_EVENTS, c.get(f"/v1/tasks/{'0' * 32}/events", headers=auth()))
    ex.assert_exercised(TASK_EVENTS_RESPONSES)


DELETE_CONVERSATION_RESPONSES = covers(
    (DELETE_CONVERSATION, 204, None), (DELETE_CONVERSATION, 401, "unauthenticated"), (DELETE_CONVERSATION, 422, None))


def test_delete_conversation_responses_match_contract(settings):
    ex = Exercise()
    with make_client(settings, reply("一")) as c:
        meta = parse_sse(chat_send(c).text)[0][0]
        assert meta["event"] == "meta"
        conversation = meta["data"]["conversationId"]
        deleted = ex.check(DELETE_CONVERSATION, c.delete(f"/v1/conversations/{conversation}", headers=auth()))
        assert deleted.content == b""
        ex.check(DELETE_CONVERSATION, c.delete(f"/v1/conversations/{conversation}"))
        ex.check(DELETE_CONVERSATION, c.delete(f"/v1/conversations/{'x' * 40}", headers=auth()))
    ex.assert_exercised(DELETE_CONVERSATION_RESPONSES)


QUOTA_RESPONSES = covers((QUOTA, 200, None), (QUOTA, 401, "unauthenticated"))
BUDGET_RESPONSES = covers((BUDGET, 200, None), (BUDGET, 401, "unauthenticated"), (BUDGET, 403, "forbidden"))


def test_quota_and_budget_responses_match_contract(settings):
    ex = Exercise()
    with make_client(settings, reply("答"), quota=QuotaConfig(daily_tokens_user=1000, daily_tokens_admin=5000)) as c:
        chat_send(c)
        assert ex.check(QUOTA, c.get("/v1/quota", headers=auth())).json() == {"usedTokens": 120, "limitTokens": 1000}
        assert ex.check(QUOTA, c.get("/v1/quota", headers=auth(admin=True))).json()["limitTokens"] == 5000
        ex.check(QUOTA, c.get("/v1/quota"))
        ex.check(BUDGET, c.get("/v1/budget"))
        ex.check(BUDGET, c.get("/v1/budget", headers=auth()))
        snapshot = ex.check(BUDGET, c.get("/v1/budget", headers=auth(admin=True))).json()
        assert re.fullmatch(r"\d{4}-\d{2}", snapshot["month"])
    ex.assert_exercised(QUOTA_RESPONSES | BUDGET_RESPONSES)


TIMING_RESPONSES = covers(
    (TIMING, 204, None), (TIMING, 401, "unauthenticated"), (TIMING, 413, "body_too_large"),
    (TIMING, 422, "invalid_body"), (TIMING, 429, "rate_limited"))


def test_client_timing_responses_match_contract(settings):
    ex = Exercise()
    json_headers = {**auth(), "Content-Type": "application/json"}
    with make_client(settings, quota=QuotaConfig(requests_per_minute=3)) as c:
        ex.check(TIMING, c.post("/v1/telemetry/client-timing", json={"firstDeltaMs": 1500}, headers=auth()))
        ex.check(TIMING, c.post("/v1/telemetry/client-timing", json={"firstDeltaMs": 1500}))
        ex.check(TIMING, c.post("/v1/telemetry/client-timing", content=b"x" * 2048, headers=json_headers))
        ex.check(TIMING, c.post("/v1/telemetry/client-timing", json={"firstDeltaMs": -1}, headers=auth()))
        limited = ex.check(TIMING, c.post("/v1/telemetry/client-timing", json={"firstDeltaMs": 1}, headers=auth()))
        assert limited.json() == {"code": "rate_limited"} and int(limited.headers["Retry-After"]) >= 1
    ex.assert_exercised(TIMING_RESPONSES)


def test_every_declared_response_is_exercised():
    """契约里每一个 (接口, 状态码, 错误码) 都有测试负责触发；新增或删除声明时这里会提醒补测试。"""
    declared = declared_triples()
    assert declared - COVERED == set(), f"契约声明了、没有测试触发的响应：{declared - COVERED}"
    assert COVERED - declared == set(), f"测试登记了、契约没声明的响应：{COVERED - declared}"


# ---- 5. SSE ----

def iter_items(lines):
    """把 SSE 的行流解析成事件 {"event", "id", "data"} 或注释 {"comment"}。"""
    event, event_id, data = None, None, []
    for line in lines:
        if line.startswith(":"):
            yield {"comment": line}
        elif line == "":
            if event is not None or data:
                assert event is not None and len(data) == 1, f"事件必须有 event 行和单行 data：{event!r} {data!r}"
                yield {"event": event, "id": event_id, "data": json.loads(data[0])}
            event, event_id, data = None, None, []
        else:
            field, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if field == "event":
                event = value
            elif field == "id":
                assert re.fullmatch(r"\d+", value), f"id 必须是非负整数：{value!r}"
                event_id = int(value)
            elif field == "data":
                data.append(value)
            else:
                raise AssertionError(f"没有声明的 SSE 字段：{line!r}")
    assert event is None and not data, "SSE 流在事件中途结束"


def parse_sse(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    items = list(iter_items(text.split("\n")))
    return [i for i in items if "event" in i], [i["comment"] for i in items if "comment" in i]


def check_stream(key: str, events: list[dict[str, Any]], comments: list[str] | None = None, *,
                 complete: bool = True) -> set[str]:
    """按 x-sse-events 核对一条完整的流，返回出现过的事件名。"""
    ext = sse_extension(key)
    mapping = ext["events"]
    kinds = [event["event"] for event in events]
    assert kinds, "流里没有事件"
    assert kinds[0] == ext["first"], f"第一条应该是 {ext['first']}：{kinds}"
    terminal = [kind for kind in kinds if kind in ext["terminal"]]
    assert len(terminal) == 1 and kinds[-1] in ext["terminal"], f"终结事件必须恰好一条且在最后：{kinds}"
    for event in events:
        assert event["event"] in mapping, f"契约没声明的事件 {event['event']}"
        assert schema_errors(mapping[event["event"]], event["data"]) == [], (event["event"], event["data"])
    if ext["id"]["present"]:
        assert events[0]["id"] is None, "第一条不带 id 行"
        seqs = [event["id"] for event in events[1:]]
        assert all(seq is not None for seq in seqs), "除第一条外都要带 id 行"
        assert seqs == sorted(set(seqs)) and (not seqs or seqs[0] >= 1), f"seq 必须严格递增：{seqs}"
    else:
        assert all(event["id"] is None for event in events), "这个接口的事件不带 id 行"
    assert not comments or (ext["heartbeat"] and set(comments) == {ext["heartbeat"]["frame"]}), comments
    if complete:
        deltas = "".join(e["data"]["text"] for e in events if e["event"] == "delta")
        done = [e["data"] for e in events if e["event"] == "done"]
        assert not done or done[0]["answer"] == deltas, "delta 依次拼接必须等于 done.answer"
        tools = [e for e in events if e["event"] in ("tool_call", "tool_result")]
        for index, tool in enumerate(tools):
            if tool["event"] == "tool_call":
                following = tools[index + 1] if index + 1 < len(tools) else None
                assert following and following["event"] == "tool_result", "tool_call 后必须有 tool_result"
                assert following["data"]["name"] == tool["data"]["name"]
        if ext["id"]["present"]:
            snapshot = events[0]["data"]
            assert snapshot["lastEventSeq"] >= (events[-1]["id"] or 0) or snapshot["status"] in ("queued", "running")
    return set(kinds)


Hit = SimpleNamespace


def test_chat_stream_carries_every_event_kind_and_optional_field(settings):
    """成功的一轮：meta、delta、tool_call、tool_result、done；done 带上 citations、pendingActions、usage.providers。"""
    providers = {"deepseek": {"inputTokens": 10, "outputTokens": 5, "cachedTokens": 0, "quotaUsd": 0.0, "calls": 1}}
    final = ModelResponse("已生成待确认操作[1]。", [], ModelUsage(10, 5, 0, providers), "stop")
    model = FakeModel(reply("", ("get_positions", {})), reply("", ("place_order", BUY)), final)
    hits = [Hit(id="trading#market-order", title="市价单是怎么成交的？", body="市价单按最新价成交", score=0.82),
            Hit(id="trading#limit-order", title="限价单是怎么成交的？", body="限价单撮合时按最新价成交", score=0.81)]
    with make_client(settings, model=model, write_tools_enabled=True, report_provider_usage=True) as c:
        c.app.state.chat.runner.retriever = lambda text: hits
        response = chat_send(c, {"message": "帮我买 100 股平安银行"})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    events, comments = parse_sse(response.text)
    kinds = check_stream(CHAT, events, comments)
    done = events[-1]["data"]
    assert kinds == {"meta", "delta", "tool_call", "tool_result", "done"}
    assert [t["name"] for t in done["toolCalls"]] == ["get_positions", "place_order"]
    assert done["pendingActions"] == [{"id": "action-1"}]
    assert [c["id"] for c in done["citations"]] == [h.id for h in hits]
    assert done["usage"]["providers"]["deepseek"]["calls"] == 1


def test_chat_stream_reports_tool_errors_in_events_and_done(settings):
    with make_client(settings, reply("", ("no_such_tool", {})), reply("没有这个工具。")) as c:
        events, _ = parse_sse(chat_send(c).text)
    check_stream(CHAT, events)
    result = next(e["data"] for e in events if e["event"] == "tool_result")
    assert result == {"name": "no_such_tool", "ok": False, "error": "unknown_tool"}
    assert events[-1]["data"]["toolCalls"] == [
        {"name": "no_such_tool", "args": {}, "ok": False, "error": "unknown_tool"}]


def test_task_stream_carries_snapshot_progress_and_resumes_from_last_event_id(settings):
    with make_client(settings, reply("", ("get_positions", {})), reply("浮盈 700 元。")) as c:
        task_id = finished_task(c, "我的平安银行浮盈多少？")
        path = f"/v1/tasks/{task_id}/events"
        events, comments = parse_sse(c.get(path, headers=auth()).text)
        kinds = check_stream(TASK_EVENTS, events, comments)
        assert kinds == {"snapshot", "progress", "meta", "delta", "tool_call", "tool_result", "done"}
        # snapshot 之后第一条带 seq 的是 progress（seq = 1）；meta 在它之后、第一个 delta 之前，不固定下标
        assert events[1]["event"] == "progress" and events[1]["id"] == 1
        kinds_in_order = [e["event"] for e in events]
        assert 1 < kinds_in_order.index("meta") < kinds_in_order.index("delta")
        snapshot = events[0]["data"]
        assert snapshot["lastEventSeq"] == events[-1]["id"] and snapshot["status"] == "completed"
        assert snapshot["partialAnswer"] == events[-1]["data"]["answer"] and snapshot["error"] is None
        # 重连：Last-Event-ID 请求头、?after（优先于请求头）、非法值（从头回放）
        for kwargs, first_seq in (({"headers": {**auth(), "Last-Event-ID": "3"}}, 4),
                                  ({"headers": {**auth(), "Last-Event-ID": "1"}, "params": {"after": "3"}}, 4),
                                  ({"headers": {**auth(), "Last-Event-ID": "abc"}}, 1)):
            resumed, _ = parse_sse(c.get(path, **kwargs).text)
            assert resumed[0]["event"] == "snapshot" and resumed[0]["id"] is None
            assert [e["id"] for e in resumed[1:]] == list(range(first_seq, events[-1]["id"] + 1))
            check_stream(TASK_EVENTS, resumed, complete=False)
            assert resumed[1:] == events[first_seq:], "补发的事件必须和第一次收到的一样"


def test_task_stream_sends_the_documented_heartbeat_while_idle(settings):
    with make_client(settings, model=SlowDeltaModel(["a", "b"], 0.6), heartbeat_s=0.1) as c:
        task_id = task_send(c, {"message": "慢任务"}).json()["taskId"]
        wait_status(c, task_id, {"running"})
        with c.stream("GET", f"/v1/tasks/{task_id}/events", headers=auth()) as response:
            items = []
            for item in iter_items(response.iter_lines()):
                items.append(item)
                if "comment" in item:
                    break
    assert items[0]["event"] == "snapshot"
    assert items[-1]["comment"] == sse_extension(TASK_EVENTS)["heartbeat"]["frame"]


def terminal_events(client: TestClient, path: str, key: str) -> list[dict[str, Any]]:
    events, comments = parse_sse(client.get(path, headers=auth()).text)
    check_stream(key, events, comments)
    return events


def chat_error(settings, *script, model=None, **kwargs) -> tuple[str, list[dict[str, Any]]]:
    with make_client(settings, *script, model=model, **kwargs) as c:
        events, _ = parse_sse(chat_send(c).text)
    return CHAT, events


def scenario_model_error(settings):
    return chat_error(settings, ModelError("a"), ModelError("b"))


def scenario_internal(settings):
    return chat_error(settings, RuntimeError("boom"))


def scenario_agent_unavailable(settings):
    # 第一次模型调用之后、第二次之前（工具执行时）熔断器打开：这一轮以 error 结束，HTTP 状态已经是 200
    holder: dict[str, TestClient] = {}
    with make_client(settings, reply("", ("get_positions", {})), reply("答"),
                     java=make_java(lambda: holder["c"].app.state.breaker.trip())) as c:
        holder["c"] = c
        events, _ = parse_sse(chat_send(c).text)
    return CHAT, events


def scenario_budget(kind):
    def run(settings):
        # 第一次调用的花费就超过限额，第二次调用前检查预算失败
        return chat_error(settings, reply("", ("get_positions", {}), input_tokens=100), reply("答"),
                          monthly_budget=fresh_budget(kind))
    return run


def scenario_task_budget_exhausted(settings):
    return chat_error(settings, reply("", ("get_positions", {})), reply("答"), task_max_tokens=200)


def scenario_task_timeout(settings):
    return chat_error(settings, model=SlowDeltaModel(["慢"] * 5, 0.3), task_wall_clock_s=0.05)


def scenario_cancelled(settings):
    with make_client(settings, model=SlowDeltaModel(["慢"] * 50, 0.2)) as c:
        task_id = task_send(c, {"message": "长任务"}).json()["taskId"]
        wait_status(c, task_id, {"running"})
        assert c.delete(f"/v1/tasks/{task_id}", headers=auth()).status_code == 202
        wait_status(c, task_id, {"cancelled"}, timeout=2.0)
        return TASK_EVENTS, terminal_events(c, f"/v1/tasks/{task_id}/events", TASK_EVENTS)


def scenario_auth_expired(settings):
    # 令牌还能活 1～2 秒：模型卡 2.4 秒，之后不再发起新的模型调用，任务以 auth_expired 结束
    with make_client(settings, model=DelayedModel(2.4, reply("", ("get_positions", {})), reply("不应答"))) as c:
        created = c.post("/v1/tasks", json={"message": "长任务"}, headers=auth(expires_in=2))
        assert created.status_code == 202
        task_id = created.json()["taskId"]
        wait_status(c, task_id, {"failed"}, timeout=6.0)
        return TASK_EVENTS, terminal_events(c, f"/v1/tasks/{task_id}/events", TASK_EVENTS)


def scenario_interrupted(settings):
    # 进程优雅退出：registry.shutdown 把运行中的任务标成 interrupted；退出后用同一套序列化函数还原这条流
    with make_client(settings, model=SlowDeltaModel(["慢"] * 50, 0.2)) as c:
        task_id = task_send(c, {"message": "长任务"}).json()["taskId"]
        wait_status(c, task_id, {"running"})
    task = c.app.state.tasks.get(USER_ID, task_id)
    wire = format_sse("snapshot", _snapshot_payload(task, task.last_event_seq))
    wire += "".join(sse_with_id(event) for event in c.app.state.tasks.replay(task, 0))
    events, comments = parse_sse(wire)
    check_stream(TASK_EVENTS, events, comments)
    return TASK_EVENTS, events


ERROR_SCENARIOS = {
    "model_error": scenario_model_error,
    "internal": scenario_internal,
    "agent_unavailable": scenario_agent_unavailable,
    "budget_monthly_exhausted": scenario_budget("monthly"),
    "budget_daily_exhausted": scenario_budget("daily"),
    "task_budget_exhausted": scenario_task_budget_exhausted,
    "task_timeout": scenario_task_timeout,
    "cancelled": scenario_cancelled,
    "auth_expired": scenario_auth_expired,
    "interrupted": scenario_interrupted,
}
# 交互日志（PostgreSQL）写入失败时才会出现，进程内存储的测试应用到不了；src 里的来源由上面的静态扫描覆盖
NEEDS_DATABASE = {"storage_unavailable"}


@pytest.mark.parametrize("code", sorted(ERROR_SCENARIOS))
def test_every_sse_error_code_is_emitted_and_matches_contract(settings, code):
    key, events = ERROR_SCENARIOS[code](settings)
    check_stream(key, events)
    last = events[-1]
    assert last["event"] == "error" and last["data"] == {"code": code}, events[-2:]


def test_every_sse_error_code_has_a_scenario():
    assert set(ERROR_SCENARIOS) | NEEDS_DATABASE == sse_error_codes()
    assert not set(ERROR_SCENARIOS) & NEEDS_DATABASE


def test_each_declared_event_kind_is_produced_by_some_stream(settings):
    """chat 流和 task 流声明的每一种事件，都被上面的真实流产生过（成功流 + 错误流）。"""
    chat_success = {"meta", "delta", "tool_call", "tool_result", "done"}
    task_success = {"snapshot", "progress", "meta", "delta", "tool_call", "tool_result", "done"}
    _, error_events = scenario_model_error(settings)
    assert chat_success | {e["event"] for e in error_events} == set(sse_extension(CHAT)["events"])
    _, cancelled = scenario_cancelled(settings)
    assert task_success | {e["event"] for e in cancelled} == set(sse_extension(TASK_EVENTS)["events"])


def test_docs_point_at_the_contract():
    name = "agent-public-v1.yaml"
    readme = (ROOT / "agent/README.md").read_text(encoding="utf-8")
    development = (ROOT / "docs/development.md").read_text(encoding="utf-8")
    assert readme.count(name) >= 2 and "改接口先改契约" in readme
    assert name in development and "test_agent_public_contract.py" in development
