import json

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.main import create_app
from app.model import ModelError
from app.quota import QuotaConfig
from tests.conftest import FakeModel, make_token, reply


def client(settings, *script, quota=None):
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"items": []}))
    model = FakeModel(*script)
    c = TestClient(create_app(settings, transport=transport, model=model, quota=quota))
    c.model = model
    return c


def events(response):
    out = []
    for block in response.text.strip().split("\n\n"):
        kind, data = block.split("\n", 1)
        out.append((kind.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return out


def auth(user_id=1001):
    return {"Authorization": f"Bearer {make_token(user_id)}"}


def test_task_limits_come_from_settings(settings):
    from app.config import Settings

    task_settings = Settings(
        AGENT_SERVICE_TOKEN=settings.agent_service_token.get_secret_value(),
        AGENT_DELEGATION_PUBLIC_KEY=settings.delegation_public_key,
        KURUMI_API_URL="http://kurumi.test",
        AGENT_STATE_DIR=str(settings.state_dir),
        AGENT_MAX_TOOL_CALLS="3",
        AGENT_MODEL_MAX_TOKENS="1024",
        AGENT_TASK_MAX_OUTPUT_TOKENS="2048",
        AGENT_TASK_MAX_TOKENS="5000",
        AGENT_TASK_WALL_CLOCK_S="12.5",
        AGENT_TOOL_RESULT_MAX_CHARS="1024",
    )
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"items": []}))
    app = create_app(task_settings, transport=transport, model=FakeModel())
    with TestClient(app):
        limits = app.state.chat.limits
        assert (limits.max_tool_calls, limits.max_output_tokens, limits.max_task_output_tokens,
                limits.max_total_tokens, limits.wall_clock_s, limits.tool_result_max_chars) == \
            (3, 1024, 2048, 5000, 12.5, 1024)


def test_task_limits_have_p1_defaults(settings):
    from app.config import Settings

    default = Settings(AGENT_SERVICE_TOKEN=settings.agent_service_token.get_secret_value(),
                       AGENT_DELEGATION_PUBLIC_KEY=settings.delegation_public_key)
    assert (default.max_tool_calls, default.model_max_tokens, default.task_max_output_tokens,
            default.task_max_tokens, default.task_wall_clock_s, default.tool_result_max_chars) == \
        (8, 4096, None, None, None, None)
    # 任务输出上限不设时跟随单次响应上限（默认 4096，保持 P1 行为）
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"items": []}))
    app = create_app(default, transport=transport, model=FakeModel())
    with TestClient(app):
        assert app.state.chat.limits.max_task_output_tokens == 4096
        assert app.state.chat.limits.tool_result_max_chars is None


def test_healthz(settings):
    with client(settings) as c:
        assert c.get("/healthz").json() == {"status": "ok"}


def test_chat_streams_sse(settings):
    with client(settings, reply("你好")) as c:
        r = c.post("/v1/chat", json={"message": "  你好  "}, headers=auth())
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    got = events(r)
    assert [k for k, _ in got] == ["meta", "delta", "done"]
    assert got[2][1]["answer"] == "你好"


def test_chat_requires_jwt(settings):
    with client(settings) as c:
        assert c.post("/v1/chat", json={"message": "你好"}).status_code == 401


def test_chat_validates_body(settings):
    with client(settings) as c:
        for body in ({"message": "   "}, {"message": "x" * 2001}, {"message": "hi", "userId": 1002},
                     {"message": "hi", "conversationId": "../x"}):
            assert c.post("/v1/chat", json=body, headers=auth()).status_code == 422, body


def test_conversation_continues_only_for_its_owner(settings):
    with client(settings, reply("一"), reply("二"), reply("三")) as c:
        cid = events(c.post("/v1/chat", json={"message": "第一句"}, headers=auth(1001)))[0][1]["conversationId"]
        c.post("/v1/chat", json={"message": "第二句", "conversationId": cid}, headers=auth(1001))
        c.post("/v1/chat", json={"message": "别人的", "conversationId": cid}, headers=auth(1002))
        model = c.model
    owner_second, other = model.calls[1][0], model.calls[2][0]
    assert [m["content"] for m in owner_second[1:]] == ["第一句", "一", "第二句"]
    assert [m["content"] for m in other[1:]] == ["别人的"]


def test_delete_conversation(settings):
    with client(settings, reply("一"), reply("二")) as c:
        cid = events(c.post("/v1/chat", json={"message": "第一句"}, headers=auth()))[0][1]["conversationId"]
        assert c.delete(f"/v1/conversations/{cid}", headers=auth()).status_code == 204
        assert c.delete(f"/v1/conversations/{'x' * 300}", headers=auth()).status_code == 422
        c.post("/v1/chat", json={"message": "再来", "conversationId": cid}, headers=auth())
        assert len(c.model.calls[1][0]) == 2


def test_rate_limit_returns_429_with_retry_after(settings):
    with client(settings, *[reply("好")] * 3, quota=QuotaConfig(requests_per_minute=2)) as c:
        codes = [c.post("/v1/chat", json={"message": "hi"}, headers=auth()).status_code for _ in range(3)]
        limited = c.post("/v1/chat", json={"message": "hi"}, headers=auth())
        other_user = c.post("/v1/chat", json={"message": "hi"}, headers=auth(1002))
    assert codes == [200, 200, 429]
    assert limited.json() == {"code": "rate_limited"} and int(limited.headers["Retry-After"]) >= 1
    assert other_user.status_code == 200


def test_daily_token_quota(settings):
    big = reply("好", input_tokens=900, output_tokens=200)
    with client(settings, big, reply("好"), quota=QuotaConfig(daily_tokens_user=1000, daily_tokens_admin=5000)) as c:
        assert c.post("/v1/chat", json={"message": "hi"}, headers=auth()).status_code == 200
        assert c.get("/v1/quota", headers=auth()).json() == {"usedTokens": 1100, "limitTokens": 1000}
        over = c.post("/v1/chat", json={"message": "hi"}, headers=auth())
        assert over.status_code == 429 and over.json() == {"code": "daily_quota_exceeded"}
        admin = {"Authorization": f"Bearer {make_token(1001, admin=True)}"}
        assert c.get("/v1/quota", headers=admin).json()["limitTokens"] == 5000
        assert c.post("/v1/chat", json={"message": "hi"}, headers=admin).status_code == 200


def test_model_failure_retries_once_then_breaker_opens(settings):
    with client(settings, ModelError("a"), ModelError("b"), reply("恢复")) as c:
        first = events(c.post("/v1/chat", json={"message": "hi"}, headers=auth()))
        assert first[-1] == ("error", {"code": "model_error"})
        assert len(c.model.calls) == 2  # 重试了一次
        blocked = c.post("/v1/chat", json={"message": "hi"}, headers=auth())
        assert blocked.status_code == 503 and blocked.json() == {"code": "agent_unavailable"}
        assert len(c.model.calls) == 2  # 熔断期间不调用模型
        c.app.state.breaker.reset()
        assert events(c.post("/v1/chat", json={"message": "hi"}, headers=auth()))[-1][1]["answer"] == "恢复"


def test_single_failure_is_retried_transparently(settings):
    with client(settings, ModelError("a"), reply("好")) as c:
        got = events(c.post("/v1/chat", json={"message": "hi"}, headers=auth()))
    assert got[-1][1]["answer"] == "好"


def test_quota_values_come_from_settings(settings):
    custom = settings.model_copy(update={"requests_per_minute": 1})
    with client(custom, reply("好"), reply("好")) as c:
        assert c.post("/v1/chat", json={"message": "hi"}, headers=auth()).status_code == 200
        assert c.post("/v1/chat", json={"message": "hi"}, headers=auth()).status_code == 429


def test_api_docs_are_not_exposed(settings):
    client = TestClient(create_app(settings))
    assert [client.get(p).status_code for p in ("/docs", "/redoc", "/openapi.json")] == [404] * 3


def test_unauthenticated_body_is_a_top_level_code(settings):
    from typing import Annotated

    from fastapi import Depends

    from app.auth import CurrentUser, current_user

    app = create_app(settings)

    @app.get("/me")
    def me(user: Annotated[CurrentUser, Depends(current_user)]):
        return {}

    client = TestClient(app)  # 不进入 lifespan 也能正确返回 401
    r = client.get("/me")
    assert r.status_code == 401 and r.json() == {"code": "unauthenticated"}
    assert r.headers["WWW-Authenticate"] == "Bearer"


def test_model_is_closed_on_shutdown(settings):
    closed = []

    class Closable(FakeModel):
        async def aclose(self):
            closed.append(True)

    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"items": []}))
    with TestClient(create_app(settings, transport=transport, model=Closable())):
        pass
    assert closed == [True]


def test_empty_model_key_fails_at_startup(settings):
    import pytest

    blank = settings.model_copy(update={"deepseek_api_key": SecretStr("  ")})
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"), TestClient(create_app(blank)):
        pass


def test_cors_allows_only_configured_frontend(settings):
    with client(settings) as c:
        ok = c.options("/v1/chat", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
                                            "Access-Control-Request-Headers": "authorization,content-type"})
        bad = c.options("/v1/chat", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in bad.headers


def test_cors_allows_task_headers_but_not_arbitrary_ones(settings):
    def preflight(c, method, path, headers):
        return c.options(path, headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": method,
                                        "Access-Control-Request-Headers": headers})

    with client(settings) as c:
        create = preflight(c, "POST", "/v1/tasks", "authorization,content-type,idempotency-key")
        resume = preflight(c, "GET", "/v1/tasks/t1/events", "authorization,last-event-id")
        other = preflight(c, "POST", "/v1/tasks", "authorization,x-evil")
    assert create.status_code == 200 and create.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert resume.status_code == 200 and resume.headers["access-control-allow-origin"] == "http://localhost:5173"
    # 白名单精确比对，误加别的头也会失败；accept、accept-language、content-language 是 Starlette 固定带上的安全列表头
    allow_headers = create.headers.get("access-control-allow-headers", "")
    allowed = {h.strip().lower() for h in allow_headers.split(",") if h.strip()}
    assert allowed == {"accept", "accept-language", "content-language", "content-type",
                       "authorization", "idempotency-key", "last-event-id", "traceparent"}
    assert other.status_code == 400


def test_requests_during_breaker_do_not_use_rate_limit(settings):
    with client(settings, reply("好"), quota=QuotaConfig(requests_per_minute=1)) as c:
        c.app.state.breaker.trip()
        for _ in range(3):
            assert c.post("/v1/chat", json={"message": "hi"}, headers=auth()).status_code == 503
        c.app.state.breaker.reset()
        assert c.post("/v1/chat", json={"message": "hi"}, headers=auth()).status_code == 200


def test_exhausted_budget_returns_503_with_reason_and_admin_can_see_spend(settings):
    from decimal import Decimal

    from app.budget import MonthlyBudget, Prices
    from app.model import ModelUsage

    budget = MonthlyBudget(Decimal("0.01"), Prices(Decimal(1000), Decimal(0), Decimal(0)), None)
    with TestClient(create_app(settings, transport=httpx.MockTransport(lambda r: httpx.Response(200)),
                               model=FakeModel(), monthly_budget=budget)) as c:
        budget.charge(ModelUsage(input_tokens=1000))
        r = c.post("/v1/chat", json={"message": "hi"}, headers=auth())
        assert r.status_code == 503 and r.json()["code"] == "budget_monthly_exhausted"
        assert int(r.headers["Retry-After"]) >= 1
        assert c.get("/v1/budget", headers=auth()).status_code == 403
        admin = {"Authorization": f"Bearer {make_token(1, admin=True)}"}
        assert c.get("/v1/budget", headers=admin).json()["monthLimit"] == 0.01
