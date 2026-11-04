from decimal import Decimal

import httpx
import pytest
import respx

from app.contract.generated import OPERATIONS
from app.kurumi.client import KurumiApiError, KurumiClient
from tests.conftest import TEST_SERVICE_TOKEN

BASE = "http://kurumi.test"
QUOTE = {"stockNumber": "600519", "stockName": "贵州茅台", "price": 1450.000, "priceTime": "2026-10-27T15:00:00+08:00",
         "prevClose": None, "change": None, "changePct": None, "turnoverRate": 0.09}
pytestmark = pytest.mark.anyio


def args(name, **kw):
    return OPERATIONS[name].args.model_validate(kw)


@pytest.fixture
async def client():
    async with httpx.AsyncClient(base_url=BASE) as http:
        yield KurumiClient(http, TEST_SERVICE_TOKEN)


@respx.mock
async def test_sends_service_token_and_user_jwt_and_parses_response(client):
    route = respx.get(f"{BASE}/internal/agent/v1/stocks/600519/quote").respond(json=QUOTE)
    result = await client.call("get_realtime_quote", args("get_realtime_quote", stockNumber="600519"), "user-jwt")
    request = route.calls.last.request
    assert request.headers["X-Service-Token"] == TEST_SERVICE_TOKEN
    assert request.headers["Authorization"] == "Bearer user-jwt"
    assert result.data.price == Decimal("1450")
    assert result.raw == route.calls.last.response.text


@respx.mock
async def test_query_parameters_use_contract_names(client):
    route = respx.get(f"{BASE}/internal/agent/v1/stocks/000001/bars").respond(
        json={"stockNumber": "000001", "stockName": None, "items": [], "summary": None})
    await client.call("get_daily_bars", args("get_daily_bars", stockNumber="000001", **{"from": "2026-10-01"}, limit=5),
                      "t")
    params = route.calls.last.request.url.params
    assert dict(params) == {"from": "2026-10-01", "limit": "5"}


@respx.mock
async def test_problem_details_become_error_code(client):
    respx.get(f"{BASE}/internal/agent/v1/stocks/999999/quote").respond(
        404, json={"type": "about:blank", "title": "Not Found", "status": 404, "code": "stock_not_found"})
    with pytest.raises(KurumiApiError) as e:
        await client.call("get_realtime_quote", args("get_realtime_quote", stockNumber="999999"), "t")
    assert (e.value.code, e.value.status) == ("stock_not_found", 404)


@respx.mock
async def test_error_detail_is_logged_without_tokens(client, caplog):
    respx.get(f"{BASE}/internal/agent/v1/account").respond(
        404, json={"type": "about:blank", "title": "x", "status": 404, "code": "account_not_found", "detail": "排查用"})
    with pytest.raises(KurumiApiError):
        await client.call("get_account", args("get_account"), "secret-user-jwt")
    assert "account_not_found" in caplog.text and "排查用" in caplog.text
    assert "secret-user-jwt" not in caplog.text and TEST_SERVICE_TOKEN not in caplog.text


@respx.mock
async def test_read_is_retried_once_after_5xx(client):
    route = respx.get(f"{BASE}/internal/agent/v1/stocks/600519/quote")
    route.side_effect = [httpx.Response(500, json={"code": "internal"}), httpx.Response(200, json=QUOTE)]
    result = await client.call("get_realtime_quote", args("get_realtime_quote", stockNumber="600519"), "t")
    assert result.data.stockNumber == "600519" and route.call_count == 2


@respx.mock
async def test_gives_up_after_second_5xx(client):
    route = respx.get(f"{BASE}/internal/agent/v1/account").respond(500, json={"code": "internal"})
    with pytest.raises(KurumiApiError) as e:
        await client.call("get_account", args("get_account"), "t")
    assert e.value.code == "internal" and route.call_count == 2


@respx.mock
async def test_network_error_is_retried_then_reported(client):
    route = respx.get(f"{BASE}/internal/agent/v1/account").mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(KurumiApiError) as e:
        await client.call("get_account", args("get_account"), "t")
    assert e.value.code == KurumiApiError.UNAVAILABLE and route.call_count == 2


@respx.mock
async def test_response_not_matching_contract_is_an_error(client):
    respx.get(f"{BASE}/internal/agent/v1/account").respond(json={"cash": "lots"})
    with pytest.raises(KurumiApiError) as e:
        await client.call("get_account", args("get_account"), "t")
    assert e.value.code == KurumiApiError.BAD_RESPONSE


@respx.mock
async def test_path_parameter_is_escaped(client):
    # 参数模型已经限制为 6 位数字；这里绕过校验，确认即使有异常值也不会拼出别的路径
    bad = OPERATIONS["get_realtime_quote"].args.model_construct(stockNumber="../account")
    route = respx.get(f"{BASE}/internal/agent/v1/stocks/..%2Faccount/quote").respond(json=QUOTE)
    await client.call("get_realtime_quote", bad, "t")
    assert route.called


@respx.mock
async def test_error_body_that_is_not_an_object(client):
    respx.get(f"{BASE}/internal/agent/v1/account").respond(400, json=["oops"])
    with pytest.raises(KurumiApiError) as e:
        await client.call("get_account", args("get_account"), "t")
    assert (e.value.code, e.value.status) == (KurumiApiError.BAD_RESPONSE, 400)


@respx.mock
async def test_traceparent_is_forwarded_only_inside_a_request(client):
    from app.trace_context import TraceContextMiddleware

    route = respx.get(f"{BASE}/internal/agent/v1/stocks/600519/quote").respond(json=QUOTE)
    # 不在请求里（MCP、定时入库）：不带 traceparent，由 Java 自己生成
    await client.call("get_realtime_quote", args("get_realtime_quote", stockNumber="600519"), "user-jwt")
    assert "traceparent" not in route.calls.last.request.headers

    incoming = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"

    async def app(scope, receive, send):
        await client.call("get_realtime_quote", args("get_realtime_quote", stockNumber="600519"), "user-jwt")

    async def no_op(_message=None):
        return None

    await TraceContextMiddleware(app)({"type": "http", "headers": [(b"traceparent", incoming.encode())]}, no_op, no_op)
    forwarded = route.calls.last.request.headers["traceparent"]
    assert forwarded.split("-")[1] == "4bf92f3577b34da6a3ce929d0e0e4736"
