"""MCP 只读适配器的鉴权、越权与契约用例（P2 T8，ADR 0017）。

这些用例是 P2 退出条件之一（越权用例 100%）：无/错 token 401、伪造 userId 无效、
身份只来自 JWT、跨用户不可越权、tools/list 无写工具且与内部只读接口一一对应、
Java 错误转 isError、日志不含 token。

测试通过 ASGI 直接打 `create_app()`，不起真实端口；Java 用 respx mock，MCP 自己的请求
pass-through 到 ASGI transport（见 `mcp_pass_through()`）。
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
import respx
import yaml
from pydantic import ValidationError, create_model

import mcp_server.server as server_module
from app.contract.generated import OPERATIONS, Account, Operation, get_account_args
from evals.schema import Tool as CatalogTool
from mcp_server.__main__ import describe_config_error
from mcp_server.config import McpSettings
from mcp_server.server import create_app, create_server
from mcp_server.tools import _arg_model, load_read_tools
from tests.conftest import TEST_JWT_SECRET, TEST_SERVICE_TOKEN

pytestmark = pytest.mark.anyio

MCP_BASE = "http://127.0.0.1:19000"
API_BASE = "https://kurumi.test"
PROTOCOL_VERSION = "2025-11-25"
CATALOG = Path(__file__).resolve().parents[1] / "evals" / "tools.yaml"
WRITE_TOOLS = {"place_order", "cancel_order", "add_to_watchlist", "remove_from_watchlist"}

ACCOUNT = {
    "cash": 1000.5,
    "marketValue": 2000,
    "positionCount": 1,
    "priceTime": "2026-10-27T15:00:00+08:00",
    "totalAssets": 3000.5,
    "unpricedStocks": [],
    "unrealizedPnl": 12.5,
}


def read_tools_from_catalog() -> dict[str, CatalogTool]:
    """独立从 tools.yaml 读工具目录（不经过被测模块），用来对照 tools/list 和契约。"""
    items = yaml.safe_load(CATALOG.read_text())
    tools = {t.name: t for t in (CatalogTool.model_validate(item) for item in items)}
    return {name: tool for name, tool in tools.items() if tool.kind == "read"}


def make_settings(**overrides: Any) -> McpSettings:
    values = {
        "AGENT_SERVICE_TOKEN": TEST_SERVICE_TOKEN,
        "JWT_SECRET": TEST_JWT_SECRET,
        "KURUMI_API_URL": API_BASE,
        "MCP_HOST": "127.0.0.1",
        "MCP_PORT": 19000,
    }
    values.update(overrides)
    return McpSettings(**values)


def token_for(user_id: int = 1001, *, secret: str = TEST_JWT_SECRET, issuer: str = "kurumistock",
              expires_in: int = 3600, **extra: Any) -> str:
    now = int(time.time())
    claims = {"iss": issuer, "sub": str(user_id), "iat": now, "exp": now + expires_in,
              "username": f"user{user_id}", "roles": ["USER"], **extra}
    return jwt.encode(claims, secret, algorithm="HS256")


@contextmanager
def mcp_pass_through():
    """respx 只 mock Java；发往 MCP 的 ASGI 请求 pass-through 到自己的 transport。

    Java 的请求如果没有对应 mock 会直接报错，用例失败，从而断言「本不该调用 Java」的情况。
    """
    with respx.mock:
        respx.route(method="POST", url__startswith=f"{MCP_BASE}/").pass_through()
        yield


class McpHttp:
    """MCP 的 ASGI 客户端 + 常用 JSON-RPC 操作。"""

    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def post(self, body: dict[str, Any], *, token: str | None = None, session_id: str | None = None):
        headers = {"Accept": "application/json, text/event-stream"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if session_id is not None:
            headers["mcp-session-id"] = session_id
        return await self.client.post("/mcp", json=body, headers=headers)

    async def initialize(self, token: str) -> str:
        response = await self.post(_body("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "0"},
        }), token=token)
        assert response.status_code == 200, response.text
        session_id = response.headers.get("mcp-session-id")
        assert session_id, "initialize 没有返回 session id"
        assert _single(response)["result"]["protocolVersion"]
        await self.post(_body("notifications/initialized", request_id=None), token=token, session_id=session_id)
        return session_id

    async def list_tools(self, token: str, session_id: str) -> list[dict[str, Any]]:
        response = await self.post(_body("tools/list"), token=token, session_id=session_id)
        assert response.status_code == 200, response.text
        return _single(response)["result"]["tools"]

    async def call_tool(self, token: str, session_id: str, name: str,
                        arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        body = _body("tools/call", {"name": name, "arguments": arguments or {}}, request_id=2)
        response = await self.post(body, token=token, session_id=session_id)
        assert response.status_code == 200, response.text
        return _single(response)["result"]


def _body(method: str, params: dict[str, Any] | None = None, *, request_id: int | None = 1) -> dict[str, Any]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        body["id"] = request_id
    if params is not None:
        body["params"] = params
    return body


def _messages(response: httpx.Response) -> list[dict[str, Any]]:
    """把一次响应拆成 JSON-RPC 消息（服务端默认用 SSE 返回）。"""
    content_type = response.headers.get("content-type", "")
    if content_type.split(";")[0] == "application/json":
        return [response.json()]
    assert content_type.startswith("text/event-stream"), content_type
    return [
        json.loads(line[len("data: "):])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def _single(response: httpx.Response) -> dict[str, Any]:
    messages = _messages(response)
    assert messages, f"没有 JSON-RPC 消息: {response.text!r}"
    return messages[0]


def text_of(result: dict[str, Any]) -> str:
    return result["content"][0]["text"]


@pytest.fixture
async def settings() -> McpSettings:
    return make_settings()


@pytest.fixture
async def mcp(settings):
    """MCP 的 ASGI app；不 mock Java，只用于鉴权/契约用例。"""
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url=MCP_BASE) as http:
            yield McpHttp(http)


# ---- 最小鉴权：无 token / 错 token / 过期 token 一律 401 ----

@pytest.mark.parametrize("token", [None, "not-a-jwt"])
async def test_requests_without_valid_token_get_401(mcp, token):
    response = await mcp.post(_body("initialize", {
        "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
        "clientInfo": {"name": "pytest", "version": "0"},
    }), token=token)
    assert response.status_code == 401
    assert "invalid_token" in response.text


async def test_tools_list_without_token_get_401(mcp):
    response = await mcp.post(_body("tools/list"))
    assert response.status_code == 401


async def test_wrong_signature_is_401(mcp):
    response = await mcp.post(_body("tools/list"), token=token_for(secret="x" * 40))
    assert response.status_code == 401


async def test_wrong_issuer_is_401(mcp):
    response = await mcp.post(_body("tools/list"), token=token_for(issuer="somebody-else"))
    assert response.status_code == 401


async def test_expired_token_is_401(mcp):
    response = await mcp.post(_body("tools/list"), token=token_for(expires_in=-60))
    assert response.status_code == 401


async def test_non_bearer_scheme_is_401(mcp):
    response = await mcp.client.post(
        "/mcp", json=_body("tools/list"),
        headers={"Accept": "application/json, text/event-stream", "Authorization": "Basic abc"},
    )
    assert response.status_code == 401


# ---- tools/list：只有只读工具，且与内部只读接口一一对应 ----

async def test_tools_list_with_valid_token(mcp):
    session_id = await mcp.initialize(token_for())
    assert await mcp.list_tools(token_for(), session_id)


async def test_tools_list_has_no_write_tools(mcp):
    session_id = await mcp.initialize(token_for())
    tools = await mcp.list_tools(token_for(), session_id)
    names = {tool["name"] for tool in tools}
    assert names & WRITE_TOOLS == set()
    assert names <= set(read_tools_from_catalog())


async def test_tools_list_matches_read_catalog_and_contract(mcp):
    session_id = await mcp.initialize(token_for())
    listed = {tool["name"]: tool for tool in await mcp.list_tools(token_for(), session_id)}
    read_tools = read_tools_from_catalog()
    # 一一对应：tools/list == tools.yaml 的只读工具 == 契约里的内部只读接口
    assert set(listed) == set(read_tools) == set(OPERATIONS)
    # 记忆读写是服务接口，不对外暴露（p3-memory-plan §2：MCP 不暴露记忆）
    assert not set(listed) & {"get_memories", "write_memories"}
    for name, tool in listed.items():
        assert tool["description"] == read_tools[name].description
        # 参数 Schema 直接来自契约的参数模型
        assert tool["inputSchema"] == OPERATIONS[name].args.model_json_schema(by_alias=True)


async def test_tools_call_without_session_does_not_execute(mcp):
    response = await mcp.post(_body("tools/call", {"name": "get_account", "arguments": {}}),
                             token=token_for())
    # 没有 session id 的 tools/call 不能绕过初始化直接执行
    assert response.status_code in (400, 404, 401)
    assert "result" not in response.text


# ---- 工具目录与契约双向一致：任一边多出来都在启动时失败 ----

async def test_contract_operation_without_read_tool_fails_startup(monkeypatch):
    extra = Operation("unlisted_read", "GET", "/internal/agent/v1/unlisted", "契约里多出来的接口", None,
                      get_account_args, {}, Account)
    monkeypatch.setitem(OPERATIONS, "unlisted_read", extra)
    with pytest.raises(ValueError, match="unlisted_read"):
        load_read_tools()


async def test_read_tool_without_contract_operation_fails_startup(monkeypatch):
    monkeypatch.delitem(OPERATIONS, "get_account")
    with pytest.raises(ValueError, match="get_account"):
        load_read_tools()


# ---- tools/call 的鉴权：先合法 initialize 建 session，再换坏凭据不能执行 ----

BAD_AUTH_CASES = ["missing", "expired", "wrong_issuer", "wrong_signature", "basic_scheme"]


@pytest.mark.parametrize("case", BAD_AUTH_CASES)
async def test_tools_call_rejects_bad_credentials_after_initialize(settings, case):
    session_token = token_for()
    authorization = {
        "missing": None,
        "expired": f"Bearer {token_for(expires_in=-60)}",
        "wrong_issuer": f"Bearer {token_for(issuer='somebody-else')}",
        "wrong_signature": f"Bearer {token_for(secret='x' * 40)}",
        "basic_scheme": "Basic abc",
    }[case]
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=MCP_BASE) as http:
            mcp = McpHttp(http)
            router = respx.mock(assert_all_called=False)
            with router:
                router.route(method="POST", url__startswith=f"{MCP_BASE}/").pass_through()
                java = router.route(method="GET", url__startswith=f"{API_BASE}/internal/").respond(json={})
                session_id = await mcp.initialize(session_token)
                headers = {"Accept": "application/json, text/event-stream", "mcp-session-id": session_id}
                if authorization is not None:
                    headers["Authorization"] = authorization
                response = await mcp.client.post(
                    "/mcp", json=_body("tools/call", {"name": "get_account", "arguments": {}}), headers=headers)
            assert response.status_code == 401
            assert "invalid_token" in response.text
            assert java.call_count == 0


async def test_tools_call_rejected_after_session_token_expires(settings):
    # 同一 session 先合法初始化，等 token 真的过期后再调 tools/call：401 且不发请求到 Java
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=MCP_BASE) as http:
            mcp = McpHttp(http)
            router = respx.mock(assert_all_called=False)
            with router:
                router.route(method="POST", url__startswith=f"{MCP_BASE}/").pass_through()
                java = router.route(method="GET", url__startswith=f"{API_BASE}/internal/").respond(json={})
                # exp 按整秒算，expires_in=1 时刚好在整秒前签发，token 活不到 initialize。2 秒保证至少还有 1 秒。
                # 紧挨着 initialize 签发，应用启动的时间不占 token 的寿命
                token = token_for(expires_in=2)
                session_id = await mcp.initialize(token)
                await asyncio.sleep(2.2)
                response = await mcp.post(_body("tools/call", {"name": "get_account", "arguments": {}}),
                                          token=token, session_id=session_id)
            assert response.status_code == 401
            assert java.call_count == 0


# ---- 伪造身份：所有只读工具的参数里带 userId / 多余字段一律拒绝，且不改变身份、不发请求 ----

async def _call_with_java_spy(settings, tool_name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], list]:
    """在 mock 掉所有 Java 请求的情况下调一次 tools/call；返回 (MCP result, Java 请求记录)。"""
    token = token_for(1001)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=MCP_BASE) as http:
            mcp = McpHttp(http)
            # 括号形式会建一个局部 router；路由必须注册在它上面，不能用全局 respx.route
            router = respx.mock(assert_all_called=False)
            with router:
                router.route(method="POST", url__startswith=f"{MCP_BASE}/").pass_through()
                java = router.route(method="GET", url__startswith=f"{API_BASE}/internal/").respond(json={})
                session_id = await mcp.initialize(token)
                result = await mcp.call_tool(token, session_id, tool_name, arguments)
            return result, list(java.calls)


@pytest.mark.parametrize("tool_name", sorted(read_tools_from_catalog()))
@pytest.mark.parametrize("forged", [{"userId": 2002}, {"user_id": 2002}, {"uid": 2002}, {"unexpected": "x"}])
async def test_forged_arguments_rejected_for_every_read_tool(settings, tool_name, forged):
    result, java_calls = await _call_with_java_spy(settings, tool_name, forged)
    assert result["isError"] is True
    # 越权参数不会变成身份，也不会发出请求到 Java
    assert java_calls == []


async def test_forged_user_id_with_otherwise_valid_arguments(settings):
    result, java_calls = await _call_with_java_spy(
        settings, "get_realtime_quote", {"stockNumber": "600519", "userId": 2002})
    assert result["isError"] is True
    assert java_calls == []


async def test_every_tool_argument_model_forbids_extra_fields():
    # 不依赖各契约模型自己的配置：MCP 层显式钉 extra="forbid"
    for name in read_tools_from_catalog():
        assert _arg_model(name).model_config.get("extra") == "forbid", name


async def test_read_tool_with_identity_argument_fails_startup(monkeypatch):
    # 契约里出现 userId 这类身份参数时，适配器启动失败（身份只能来自 JWT）
    bad_args = create_model("BadAccountArgs", __base__=get_account_args, userId=(int, ...))
    bad_op = Operation("get_account", "GET", "/internal/agent/v1/account", "账户", None, bad_args, {}, Account)
    monkeypatch.setitem(OPERATIONS, "get_account", bad_op)
    with pytest.raises(ValueError, match="userId"):
        load_read_tools()


async def test_unknown_tool_is_iserror(mcp):
    with mcp_pass_through():
        session_id = await mcp.initialize(token_for())
        result = await mcp.call_tool(token_for(), session_id, "place_order", {"stockNumber": "600519"})
    assert result["isError"] is True
    assert "place_order" in text_of(result)


# ---- 跨用户：session 不能换身份复用，两个用户各拿各的数据 ----

async def test_session_cannot_be_reused_by_another_user(mcp):
    with mcp_pass_through():
        session_id = await mcp.initialize(token_for(1001))
        response = await mcp.post(_body("tools/call", {"name": "get_account", "arguments": {}}),
                                  token=token_for(2002), session_id=session_id)
    assert response.status_code == 404


# ---- 身份只来自 JWT：转发的是调用方自己的 JWT 和服务令牌 ----

async def test_tools_call_forwards_caller_jwt_and_service_token(mcp):
    token = token_for(1001)
    with mcp_pass_through():
        java = respx.get(f"{API_BASE}/internal/agent/v1/account").respond(json=ACCOUNT)
        session_id = await mcp.initialize(token)
        result = await mcp.call_tool(token, session_id, "get_account")
    assert result["isError"] is False
    request = java.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {token}"
    assert request.headers["X-Service-Token"] == TEST_SERVICE_TOKEN
    # 成功时把 Java 的原始 JSON 文本交给模型
    assert json.loads(text_of(result)) == ACCOUNT


async def test_two_users_get_their_own_data(mcp):
    token_a, token_b = token_for(1001), token_for(2002)

    def backend(request: httpx.Request) -> httpx.Response:
        # 按调用方 JWT 返回不同账户，验证响应不会串到别的用户
        cash = 1001 if request.headers["Authorization"].rsplit(" ", 1)[-1] == token_a else 2002
        return httpx.Response(200, json={**ACCOUNT, "cash": cash})

    with mcp_pass_through():
        java = respx.get(f"{API_BASE}/internal/agent/v1/account").mock(side_effect=backend)
        session_a = await mcp.initialize(token_a)
        session_b = await mcp.initialize(token_b)
        result_a = await mcp.call_tool(token_a, session_a, "get_account")
        result_b = await mcp.call_tool(token_b, session_b, "get_account")
    assert json.loads(text_of(result_a))["cash"] == 1001
    assert json.loads(text_of(result_b))["cash"] == 2002
    assert java.call_count == 2


# ---- Java 失败/不可达：转 isError，不抛未处理异常，不回显 token ----

async def test_java_problem_details_become_iserror(mcp):
    token = token_for()
    with mcp_pass_through():
        respx.get(f"{API_BASE}/internal/agent/v1/account").respond(
            403, json={"type": "about:blank", "title": "Forbidden", "status": 403,
                       "code": "forbidden", "detail": "不是你的数据"})
        session_id = await mcp.initialize(token)
        result = await mcp.call_tool(token, session_id, "get_account")
    assert result["isError"] is True
    assert json.loads(text_of(result)) == {"error": "forbidden", "status": 403}
    assert token not in text_of(result)
    assert TEST_SERVICE_TOKEN not in text_of(result)


async def test_java_5xx_becomes_iserror(mcp):
    with mcp_pass_through():
        route = respx.get(f"{API_BASE}/internal/agent/v1/account").respond(
            500, json={"type": "about:blank", "title": "Internal", "status": 500, "code": "internal"})
        session_id = await mcp.initialize(token_for())
        result = await mcp.call_tool(token_for(), session_id, "get_account")
    assert result["isError"] is True
    assert json.loads(text_of(result))["error"] == "internal"
    assert route.call_count == 2  # 读接口重试一次（ADR 0003）


async def test_java_unreachable_becomes_iserror(mcp):
    with mcp_pass_through():
        route = respx.get(f"{API_BASE}/internal/agent/v1/account").mock(
            side_effect=httpx.ConnectError("down"))
        session_id = await mcp.initialize(token_for())
        result = await mcp.call_tool(token_for(), session_id, "get_account")
    assert result["isError"] is True
    assert json.loads(text_of(result))["error"] == "backend_unavailable"
    assert route.call_count == 2
    assert API_BASE not in text_of(result)


# ---- 兜底异常：只返回固定错误码，异常文本/连接串/token 既不交给模型也不写日志 ----

def _failing_client(error: BaseException):
    class FailingClient:
        def __init__(self, *_args, **_kwargs):
            pass

        async def call(self, *_args, **_kwargs):
            raise error

    return FailingClient


@pytest.mark.parametrize(("error", "code"), [
    (RuntimeError("boom http://internal.example/token"), "internal_error"),
    (httpx.ConnectError("connect failed http://internal.example"), "backend_error"),
])
async def test_backend_failure_is_safely_reported(settings, monkeypatch, caplog, error, code):
    monkeypatch.setattr(server_module, "KurumiClient", _failing_client(error))
    token = token_for()
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=MCP_BASE) as http:
            mcp = McpHttp(http)
            session_id = await mcp.initialize(token)
            result = await mcp.call_tool(token, session_id, "get_account")
    assert result["isError"] is True
    assert json.loads(text_of(result)) == {"error": code}
    for leaked in (token, TEST_SERVICE_TOKEN, "internal.example", "boom"):
        assert leaked not in text_of(result)
        assert leaked not in caplog.text
    # 日志只记异常类型
    assert type(error).__name__ in caplog.text


async def test_backend_does_not_swallow_cancellation(settings):
    backend = server_module._Backend(settings)
    backend._client = _failing_client(asyncio.CancelledError())()
    with pytest.raises(asyncio.CancelledError):
        await backend.call("get_account", None, "token")


async def test_logs_do_not_contain_tokens(mcp, caplog):
    token = token_for()
    with mcp_pass_through():
        respx.get(f"{API_BASE}/internal/agent/v1/account").respond(
            404, json={"type": "about:blank", "title": "Not Found", "status": 404,
                       "code": "account_not_found", "detail": "排查用"})
        session_id = await mcp.initialize(token)
        result = await mcp.call_tool(token, session_id, "get_account")
    assert result["isError"] is True
    assert token not in caplog.text
    assert TEST_SERVICE_TOKEN not in caplog.text
    assert API_BASE not in caplog.text


# ---- 配置：必填、可读错误，且错误信息不回显密钥 ----

async def test_missing_required_config_raises_readable_error(monkeypatch):
    for name in ("JWT_SECRET", "AGENT_SERVICE_TOKEN", "KURUMI_API_URL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError) as error:
        McpSettings()
    message = describe_config_error(error.value)
    for name in ("JWT_SECRET", "AGENT_SERVICE_TOKEN", "KURUMI_API_URL"):
        assert name in message


async def test_public_url_defaults_to_listener_address():
    settings = make_settings()
    assert settings.public_url == "http://127.0.0.1:19000"
    assert settings.issuer_url == settings.public_url


async def test_public_url_and_issuer_can_be_configured():
    settings = make_settings(MCP_PUBLIC_URL="https://mcp.example.com/",
                             MCP_ISSUER_URL="https://issuer.example.com/")
    assert settings.public_url == "https://mcp.example.com"  # 结尾斜杠被规范化掉
    assert settings.issuer_url == "https://issuer.example.com"


async def test_issuer_defaults_to_configured_public_url():
    settings = make_settings(MCP_PUBLIC_URL="https://mcp.example.com")
    assert settings.issuer_url == "https://mcp.example.com"


@pytest.mark.parametrize("bad", ["mcp.example.com", "ftp://mcp.example.com", "http://", "https:///mcp"])
async def test_public_url_must_be_http_with_host(bad):
    with pytest.raises(ValidationError):
        make_settings(MCP_PUBLIC_URL=bad)


async def test_issuer_url_must_be_http_with_host():
    with pytest.raises(ValidationError):
        make_settings(MCP_ISSUER_URL="issuer.example.com")


async def test_auth_settings_use_configured_public_url():
    settings = make_settings(MCP_PUBLIC_URL="https://mcp.example.com")
    auth = create_server(settings).settings.auth
    assert auth is not None
    assert str(auth.resource_server_url) == "https://mcp.example.com"
    assert str(auth.issuer_url) == "https://mcp.example.com"


async def test_config_error_does_not_echo_secret():
    with pytest.raises(ValidationError) as error:
        make_settings(JWT_SECRET="short-secret-value", AGENT_SERVICE_TOKEN="short-service-token")
    message = describe_config_error(error.value)
    assert "short-secret-value" not in message
    assert "short-service-token" not in message


@pytest.mark.parametrize("url", ["http://127.0.0.1:8080", "http://localhost:8080",
                                 "http://[::1]:8080", "http://127.0.0.2:8080"])
async def test_loopback_plaintext_internal_url_is_allowed(url):
    assert make_settings(KURUMI_API_URL=url).kurumi_api_url == url


async def test_non_loopback_plaintext_internal_url_is_rejected():
    with pytest.raises(ValidationError, match="ALLOW_INSECURE_INTERNAL_HTTP"):
        make_settings(KURUMI_API_URL="http://kurumi.test")


async def test_insecure_switch_allows_non_loopback_plaintext():
    settings = make_settings(KURUMI_API_URL="http://kurumi.test", ALLOW_INSECURE_INTERNAL_HTTP=True)
    assert settings.kurumi_api_url == "http://kurumi.test"
    assert settings.allow_insecure_internal_http is True


async def test_https_non_loopback_internal_url_is_allowed():
    assert make_settings(KURUMI_API_URL="https://kurumi.test").kurumi_api_url == "https://kurumi.test"


async def test_kurumi_api_url_must_be_http():
    with pytest.raises(ValidationError):
        make_settings(KURUMI_API_URL="kurumi.test")
