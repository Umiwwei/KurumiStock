"""模型供应商切换（D13）：用 respx 在 HTTP 层模拟两家供应商，走真实的 OpenAI SDK。"""

import asyncio
import http.client
import importlib.util
import json
import urllib.error
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app import model as app_model
from app.budget import IDLE_PRICES, PEAK_PRICES, BudgetedModel, MonthlyBudget, Prices, priced_providers, usage_cost
from app.config import Settings
from app.eval_adapter import _add_usage, _billing, _usage
from app.main import _models, create_app
from app.metrics import MeteredModel
from app.model import ModelError, ModelResponse, ModelUsage, TextDelta, model_session
from app.providers import (
    DEEPSEEK,
    OPENCODE,
    build_models,
    conversation_session,
    providers_from_env,
    resolve_providers,
    with_failover,
)
from app.quota import BreakerGroup, CircuitBreaker, ModelUnavailable
from evals import judge as judge_module
from evals import user_sim
from evals.checks import JudgeError
from evals.faults import merge_transcripts
from evals.runner import _provider_summary
from evals.schema import Transcript, TurnRecord, Usage, UserSim
from tests.conftest import FakeModel, make_token, reply

GO = "http://go.test/v1/chat/completions"
DS = "http://ds.test/chat/completions"
GO_USAGE = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110,
            "prompt_tokens_details": {"cached_tokens": 40}, "cost": 0,
            "opencode": {"billing_source": "go", "list_cost": 0.01, "allowance": 0.006}}
DS_USAGE = {"prompt_tokens": 1_000_000, "completion_tokens": 1_000_000, "total_tokens": 2_000_000,
            "prompt_tokens_details": {"cached_tokens": 0}}


def sse(text="好", usage=None, finish="stop"):
    chunks = [{"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m",
               "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]},
              {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m",
               "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]},
              {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m", "choices": [],
               "usage": usage}]
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())


def stack(*names, on_failover=None):
    configs = resolve_providers(
        user_agent="kurumistock-test/1",
        opencode_key="go-secret" if OPENCODE in names else None,
        deepseek_key="ds-secret" if DEEPSEEK in names else None,
        opencode_base_url="http://go.test/v1", deepseek_base_url="http://ds.test")
    return with_failover(build_models(configs), 60.0, on_failover)


def collect(model):
    async def run():
        return [event async for event in model.stream([{"role": "user", "content": "x"}], None, 10)]
    return asyncio.run(run())


def final(events):
    return next(e for e in events if isinstance(e, ModelResponse))


@pytest.fixture
def api(monkeypatch):
    """两家供应商的假接口。SDK 内置了自己的 httpx（httpx2），respx 从外面拦不到，所以把路由接到 http_client 上。"""
    router = respx.MockRouter(assert_all_called=False, assert_all_mocked=True)
    transport = httpx.MockTransport(router.handler)
    real_async, real_sync = app_model.AsyncOpenAI, judge_module.OpenAI
    monkeypatch.setattr(app_model, "AsyncOpenAI",
                        lambda **kw: real_async(http_client=httpx.AsyncClient(transport=transport), **kw))
    monkeypatch.setattr(judge_module, "OpenAI",
                        lambda **kw: real_sync(http_client=httpx.Client(transport=transport), **kw))
    monkeypatch.setattr(user_sim, "OpenAI", judge_module.OpenAI)
    return router, router.post(GO), router.post(DS)


# ---- 什么时候切 ----


@pytest.mark.parametrize("failure", [
    httpx.ConnectError("boom"), httpx.ReadTimeout("slow"),
    httpx.Response(429, json={"error": {"type": "rate_limit", "message": "quota"}}),
    httpx.Response(500, json={"error": {"message": "x"}}),
    httpx.Response(503, json={"error": {"message": "x"}}),
    httpx.Response(401, json={"error": {"message": "x"}}),
    httpx.Response(403, json={"error": {"message": "x"}}),
    # 真实响应：Go 的上游不可用是 400 + server_error（2026-11-05 试调）
    httpx.Response(400, json={"error": {"type": "server_error", "message": "Upstream request failed"}}),
], ids=["connect", "timeout", "429", "500", "503", "401", "403", "400-upstream"])
def test_primary_failure_switches_to_fallback(api, failure):
    _, go, ds = api
    go.mock(side_effect=failure) if isinstance(failure, Exception) else go.mock(return_value=failure)
    ds.mock(return_value=sse("兜底", DS_USAGE))
    model, _ = stack(OPENCODE, DEEPSEEK)
    response = final(collect(model))
    assert response.text == "兜底"
    assert list(response.usage.providers) == [DEEPSEEK]
    assert ds.call_count == 1


@pytest.mark.parametrize("status", [400, 404, 422])
def test_request_error_does_not_switch(api, status):
    _, go, ds = api
    go.mock(return_value=httpx.Response(status, json={"error": {"type": "invalid_request", "message": "bad"}}))
    model, breaker = stack(OPENCODE, DEEPSEEK)
    with pytest.raises(ModelError):
        collect(model)
    assert go.call_count == 1 and ds.call_count == 0
    assert not breaker.is_open


def test_transient_failure_retries_primary_before_switching(api):
    _, go, ds = api
    go.mock(return_value=httpx.Response(500, json={"error": {"message": "x"}}))
    ds.mock(return_value=sse("兜底", DS_USAGE))
    model, _ = stack(OPENCODE, DEEPSEEK)
    collect(model)
    assert go.call_count == 2 and ds.call_count == 1


def test_primary_recovers_on_retry_without_switching(api):
    _, go, ds = api
    go.mock(side_effect=[httpx.Response(500, json={"error": {"message": "x"}}), sse("主", GO_USAGE)])
    model, _ = stack(OPENCODE, DEEPSEEK)
    assert final(collect(model)).text == "主"
    assert ds.call_count == 0


def test_no_switch_after_text_was_streamed():
    """已经给用户看到一部分文字就不能再换一家，否则内容会重复或接不上。"""

    class Partial:
        name = "go"

        async def stream(self, messages, tools, max_tokens):
            yield TextDelta("半句")
            raise ModelError("连接断了", transient=True)

    fallback = FakeModel(reply("不该用到"))
    model, _ = with_failover([Partial(), fallback], 60.0)
    with pytest.raises(ModelError):
        collect(model)
    assert fallback.calls == []


# ---- 熔断按供应商分开 ----


def test_breakers_are_per_provider(api):
    _, go, ds = api
    go.mock(return_value=httpx.Response(500, json={"error": {"message": "x"}}))
    ds.mock(return_value=sse("兜底", DS_USAGE))
    model, breaker = stack(OPENCODE, DEEPSEEK)
    collect(model)
    assert go.call_count == 2
    # 主供应商已熔断，但整体还能用：接口不该返回 503
    assert not breaker.is_open
    collect(model)
    assert go.call_count == 2 and ds.call_count == 2


def test_auth_failure_opens_only_primary_breaker(api):
    _, go, ds = api
    go.mock(return_value=httpx.Response(401, json={"error": {"message": "x"}}))
    ds.mock(return_value=sse("兜底", DS_USAGE))
    model, breaker = stack(OPENCODE, DEEPSEEK)
    collect(model)
    collect(model)
    # 401 重试没用，第二次不再白发一次请求
    assert go.call_count == 1 and ds.call_count == 2 and not breaker.is_open


def test_upstream_400_switches_without_opening_breaker(api):
    """一个请求触发的 server_error 不能让后面所有请求都改走收费的兜底。"""
    _, go, ds = api
    go.mock(side_effect=[httpx.Response(422, json={"error": {"type": "server_error", "message": "x"}}),
                         sse("主", GO_USAGE)])
    ds.mock(return_value=sse("兜底", DS_USAGE))
    model, _ = stack(OPENCODE, DEEPSEEK)
    assert final(collect(model)).text == "兜底"
    assert final(collect(model)).text == "主"


def test_all_providers_down_is_unavailable(api):
    _, go, ds = api
    go.mock(return_value=httpx.Response(500, json={"error": {"message": "x"}}))
    ds.mock(return_value=httpx.Response(500, json={"error": {"message": "x"}}))
    model, breaker = stack(OPENCODE, DEEPSEEK)
    with pytest.raises(ModelError):
        collect(model)
    assert breaker.is_open and breaker.retry_after_s() >= 1
    with pytest.raises(ModelUnavailable):
        collect(model)


def test_breaker_group_needs_all_open():
    a, b = CircuitBreaker(60), CircuitBreaker(60)
    group = BreakerGroup([a, b])
    a.trip()
    assert not group.is_open
    b.trip()
    assert group.is_open
    group.reset()
    assert not a.is_open and not b.is_open


# ---- 只配一个 Key ----


@pytest.mark.parametrize(("name", "route_index"), [(OPENCODE, 1), (DEEPSEEK, 2)])
def test_single_key_uses_that_provider_without_failover(api, name, route_index):
    routes = api
    routes[route_index].mock(return_value=sse("好", GO_USAGE))
    model, breaker = stack(name)
    assert isinstance(breaker, CircuitBreaker)  # 和接入 Go 之前的链路一样
    assert list(final(collect(model)).usage.providers) == [name]
    assert routes[1 if route_index == 2 else 2].call_count == 0


def test_blank_keys_count_as_missing():
    assert resolve_providers(user_agent="x", opencode_key="  ", deepseek_key="") == []
    names = [p.name for p in providers_from_env("x", env={"OPENCODE_API_KEY": "", "DEEPSEEK_API_KEY": "k"})]
    assert names == [DEEPSEEK]


def test_order_is_opencode_then_deepseek():
    configs = providers_from_env("x", env={"OPENCODE_API_KEY": "a", "DEEPSEEK_API_KEY": "b"})
    assert [(c.name, c.model) for c in configs] == [(OPENCODE, "deepseek-v4.1-flash"), (DEEPSEEK, "deepseek-flash")]
    assert configs[0].base_url == "https://opencode.ai/inference/go/openai/v1"


def test_config_repr_does_not_show_key():
    configs = providers_from_env("x", env={"OPENCODE_API_KEY": "secret-value"})
    assert "secret-value" not in repr(configs)


def test_app_fails_to_start_without_any_key(settings):
    blank = settings.model_copy(update={"deepseek_api_key": None, "opencode_api_key": SecretStr(" ")})
    with pytest.raises(RuntimeError, match="OPENCODE_API_KEY"), TestClient(create_app(blank)):
        pass


def test_settings_build_both_providers(settings):
    both = settings.model_copy(update={"deepseek_api_key": SecretStr("d"), "opencode_api_key": SecretStr("o")})
    assert [m.provider for m in _models(both)] == [OPENCODE, DEEPSEEK]
    only = settings.model_copy(update={"deepseek_api_key": SecretStr("d"), "opencode_api_key": None})
    assert [m.provider for m in _models(only)] == [DEEPSEEK]


# ---- 请求头和 Key 不串 ----


def test_headers_and_keys_stay_with_their_provider(api):
    _, go, ds = api
    go.mock(return_value=httpx.Response(500, json={"error": {"message": "x"}}))
    ds.mock(return_value=sse("兜底", DS_USAGE))
    model, _ = stack(OPENCODE, DEEPSEEK)
    collect(model)
    to_go, to_ds = go.calls.last.request, ds.calls.last.request
    assert to_go.headers["authorization"] == "Bearer go-secret"
    assert to_go.headers["user-agent"] == "kurumistock-test/1"
    assert to_go.headers["x-opencode-session"]
    assert to_ds.headers["authorization"] == "Bearer ds-secret"
    assert "x-opencode-session" not in to_ds.headers
    assert not to_ds.headers["user-agent"].startswith("kurumistock")


def test_session_header_uses_conversation_and_stays_stable(api):
    _, go, _ = api
    go.mock(side_effect=lambda request: sse("好", GO_USAGE))
    model, _ = stack(OPENCODE)

    async def run():
        model_session.set(conversation_session("conv-1"))
        for _ in range(2):
            [e async for e in model.stream([], None, 10)]

    asyncio.run(run())
    sent = {c.request.headers["x-opencode-session"] for c in go.calls}
    assert sent == {conversation_session("conv-1")}
    assert "conv-1" not in sent.pop()


def test_fixed_session_wins_over_conversation(api):
    _, go, _ = api
    go.mock(return_value=sse("好", GO_USAGE))
    configs = resolve_providers(user_agent="x", opencode_key="k", deepseek_key=None,
                                opencode_base_url="http://go.test/v1")
    model = build_models(configs, fixed_session="eval-run-1")[0]

    async def run():
        model_session.set("conv")
        [e async for e in model.stream([], None, 10)]

    asyncio.run(run())
    assert go.calls.last.request.headers["x-opencode-session"] == "eval-run-1"


def test_conversation_session_is_header_safe():
    value = conversation_session("evil\r\nx-injected: 1")
    assert value.isalnum() and len(value) == 32


# ---- 用量和计费 ----


def test_go_usage_is_read_from_stream(api):
    _, go, _ = api
    go.mock(return_value=sse("好", GO_USAGE))
    model, _ = stack(OPENCODE)
    usage = final(collect(model)).usage
    assert (usage.input_tokens, usage.output_tokens, usage.cached_tokens) == (100, 10, 40)
    assert usage.providers[OPENCODE] == {"inputTokens": 100, "outputTokens": 10, "cachedTokens": 40,
                                         "quotaUsd": 0.006, "calls": 1}


def test_deepseek_usage_has_no_quota(api):
    _, _, ds = api
    ds.mock(return_value=sse("好", DS_USAGE))
    model, _ = stack(DEEPSEEK)
    assert final(collect(model)).usage.providers[DEEPSEEK]["quotaUsd"] == 0


def test_model_usage_add_merges_providers():
    a = ModelUsage(1, 1, 0, {OPENCODE: {"inputTokens": 1, "calls": 1}})
    a.add(ModelUsage(2, 2, 0, {OPENCODE: {"inputTokens": 2, "calls": 1}, DEEPSEEK: {"inputTokens": 5, "calls": 1}}))
    assert a.providers == {OPENCODE: {"inputTokens": 3, "calls": 2}, DEEPSEEK: {"inputTokens": 5, "calls": 1}}


PRICES = Prices(Decimal(2), Decimal("0.04"), Decimal(8))


def test_budget_charges_fallback_but_not_go(tmp_path):
    budget = MonthlyBudget(Decimal(100), PRICES, tmp_path / "budget.json")
    cost = budget.charge(ModelUsage(1_000_000, 0, 0, {OPENCODE: {"inputTokens": 1_000_000, "quotaUsd": 0.25}}))
    assert cost == 0 and budget.snapshot()["monthSpent"] == 0 and budget.snapshot()["quotaUsd"] == 0.25
    cost = budget.charge(ModelUsage(1_000_000, 0, 0, {DEEPSEEK: {"inputTokens": 1_000_000}}))
    assert cost == 2 and budget.snapshot()["monthSpent"] == 2


def test_budget_without_provider_info_charges_as_before(tmp_path):
    budget = MonthlyBudget(Decimal(100), PRICES, None)
    assert budget.charge(ModelUsage(1_000_000, 0, 0)) == 2


def test_budget_stats_survive_restart_and_roll_with_month(tmp_path):
    from datetime import datetime

    from app.quota import TZ

    now = [datetime(2026, 11, 5, 12, tzinfo=TZ)]
    path = tmp_path / "budget.json"
    budget = MonthlyBudget(Decimal(100), PRICES, path, now=lambda: now[0])
    budget.charge(ModelUsage(1, 1, 0, {OPENCODE: {"quotaUsd": 0.5}}))
    budget.record_failover(429)
    budget.record_failover(500)
    again = MonthlyBudget(Decimal(100), PRICES, path, now=lambda: now[0])
    snapshot = again.snapshot()
    assert (snapshot["quotaUsd"], snapshot["failovers"], snapshot["quotaFailovers"]) == (0.5, 2, 1)
    now[0] = datetime(2026, 12, 1, 12, tzinfo=TZ)
    snapshot = again.snapshot()
    assert (snapshot["quotaUsd"], snapshot["failovers"], snapshot["quotaFailovers"]) == (0, 0, 0)


def test_budget_loads_file_without_new_fields(tmp_path):
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({"month": "2026-11", "day": "2026-11-05", "month_spent": "3", "day_spent": "1"}))
    budget = MonthlyBudget(Decimal(100), PRICES, path)
    assert budget._month_spent == 3 and budget._month_quota_usd == 0 and budget._month_failovers == 0


def test_failover_is_recorded_on_budget(api, tmp_path):
    _, go, ds = api
    go.mock(return_value=httpx.Response(429, json={"error": {"message": "quota"}}))
    ds.mock(return_value=sse("兜底", DS_USAGE))
    budget = MonthlyBudget(Decimal(100), PRICES, None)
    inner, _ = stack(OPENCODE, DEEPSEEK, on_failover=budget.record_failover)
    collect(BudgetedModel(inner, budget))
    snapshot = budget.snapshot()
    assert snapshot["failovers"] == 1 and snapshot["quotaFailovers"] == 1
    assert snapshot["monthSpent"] == 10  # 1M 输入 ¥2 + 1M 输出 ¥8


def test_default_prices_match_peak():
    fields = Settings.model_fields
    assert Prices(fields["price_input_cny"].default, fields["price_cached_input_cny"].default,
                  fields["price_output_cny"].default) == PEAK_PRICES
    assert IDLE_PRICES.input * 2 == PEAK_PRICES.input


def test_metered_model_reports_no_cost_for_go(api):
    """合入 OTel 后的回归：走 Go 时指标不能报出并不存在的花费。"""
    _, go, ds = api
    go.mock(return_value=sse("主", {**GO_USAGE, "prompt_tokens": 1_000_000}))
    ds.mock(return_value=sse("兜底", DS_USAGE))
    costs = []

    class Metrics:
        def record_model_call(self, **fields):
            costs.append((fields["provider"], fields.get("cost")))

    def metered(name):
        configs = resolve_providers(user_agent="x", opencode_key="k" if name == OPENCODE else None,
                                    deepseek_key="k" if name == DEEPSEEK else None,
                                    opencode_base_url="http://go.test/v1", deepseek_base_url="http://ds.test")
        return MeteredModel(build_models(configs)[0], Metrics(), provider=name, prices=PEAK_PRICES)

    collect(metered(OPENCODE))
    collect(metered(DEEPSEEK))
    assert costs == [(OPENCODE, 0.0), (DEEPSEEK, 10.0)]


def test_failover_app_wires_metrics_per_provider(settings, monkeypatch):
    """服务用两个 Key 启动时，能走完链路并返回组合熔断器。"""
    both = settings.model_copy(update={"deepseek_api_key": SecretStr("d"), "opencode_api_key": SecretStr("o")})
    app = create_app(both, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"items": []})))
    with TestClient(app):
        assert isinstance(app.state.breaker, BreakerGroup)


def test_usage_cost_ignores_go():
    both = ModelUsage(2, 2, 0, {OPENCODE: {"inputTokens": 1_000_000}, DEEPSEEK: {"outputTokens": 1_000_000}})
    assert usage_cost(both, PEAK_PRICES) == 8


# ---- done 事件 ----


def _chat(settings, *script, **updates):
    from app.main import create_app as make

    app = make(settings.model_copy(update=updates),
               transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"items": []})),
               model=FakeModel(*script))
    with TestClient(app) as c:
        response = c.post("/v1/chat", json={"message": "你好"},
                          headers={"Authorization": f"Bearer {make_token()}"})
    blocks = [b.split("\n", 1) for b in response.text.strip().split("\n\n")]
    return next(json.loads(d.removeprefix("data: ")) for k, d in blocks if k == "event: done")


def _reply_with_providers():
    response = reply("好")
    response.usage = ModelUsage(1, 1, 0, {OPENCODE: {"inputTokens": 1, "quotaUsd": 0.1, "calls": 1}})
    return response


def test_turn_sets_session_from_conversation(settings):
    """真实对话路径：模型调用时拿到的是这个会话的标识（状态图的节点跑在别的任务里，也要能读到）。"""
    seen = []

    class Capturing(FakeModel):
        async def stream(self, messages, tools, max_tokens):
            seen.append(model_session.get())
            async for event in super().stream(messages, tools, max_tokens):
                yield event

    app = create_app(settings, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"items": []})),
                     model=Capturing(reply("好")))
    with TestClient(app) as c:
        response = c.post("/v1/chat", json={"message": "你好"}, headers={"Authorization": f"Bearer {make_token()}"})
    meta = json.loads(response.text.split("\n\n")[0].split("\n", 1)[1].removeprefix("data: "))
    assert seen == [conversation_session(meta["conversationId"])]


def test_done_hides_providers_by_default(settings):
    assert "providers" not in _chat(settings, _reply_with_providers())["usage"]


def test_done_reports_providers_when_enabled(settings):
    usage = _chat(settings, _reply_with_providers(), report_provider_usage=True)["usage"]
    assert usage["providers"][OPENCODE]["quotaUsd"] == 0.1


# ---- 评测报告 ----


def _done_usage(provider, **entry):
    return _usage({"inputTokens": entry.get("inputTokens", 0), "outputTokens": entry.get("outputTokens", 0),
                   "providers": {provider: entry}})


def test_billing_go_only_has_quota_and_no_cost():
    billing = _billing(_done_usage(OPENCODE, inputTokens=1_000_000, quotaUsd=0.5))
    assert billing["provider"] == OPENCODE and billing["quota_usd"] == 0.5 and billing["cost_cny"] == 0


def test_billing_fallback_has_cost_peak_and_idle():
    billing = _billing(_done_usage(DEEPSEEK, inputTokens=1_000_000, outputTokens=1_000_000))
    assert billing["provider"] == DEEPSEEK and billing["quota_usd"] == 0
    assert billing["cost_cny"] == 10 and billing["cost_cny_idle"] == 5


def test_billing_marks_mixed_run():
    total = _add_usage(_done_usage(OPENCODE, inputTokens=1, quotaUsd=0.1), _done_usage(DEEPSEEK, inputTokens=1))
    assert _billing(total)["provider"] == "mixed"


def test_full_switch_to_fallback_is_still_marked_switched(api):
    """来自 DeepSeek 审阅：主供应商失败的调用没有用量，只看用量会把切换当成没发生。"""
    _, go, ds = api
    go.mock(return_value=httpx.Response(500, json={"error": {"message": "x"}}))
    ds.mock(return_value=sse("兜底", DS_USAGE))
    model, _ = stack(OPENCODE, DEEPSEEK)
    raw = final(collect(model)).usage
    usage = _usage({"inputTokens": raw.input_tokens, "outputTokens": raw.output_tokens, "providers": raw.providers})
    billing = _billing(usage)
    assert billing["provider"] == DEEPSEEK and billing["provider_switched"] is True
    summary = _provider_summary([Transcript(usage=usage, **billing)])
    assert summary["provider"] == DEEPSEEK and summary["provider_switched_runs"] == 1


def test_only_fallback_configured_is_not_a_switch(api):
    _, _, ds = api
    ds.mock(return_value=sse("好", DS_USAGE))
    model, _ = stack(DEEPSEEK)
    raw = final(collect(model)).usage
    usage = _usage({"providers": raw.providers})
    assert _billing(usage)["provider_switched"] is False


def test_billing_without_provider_info_is_unknown_not_zero():
    """测不出来和没花钱是两回事：不报 0，max_cost_cny 断言才会失败。"""
    assert _billing(Usage(input_tokens=1)) == {}


def test_report_summary_splits_by_provider():
    go = _done_usage(OPENCODE, inputTokens=10, quotaUsd=0.5, calls=1)
    ds = _done_usage(DEEPSEEK, inputTokens=1_000_000, calls=1)
    runs = [Transcript(usage=go, **_billing(go)), Transcript(usage=ds, **_billing(ds)),
            Transcript(usage=_add_usage(go, ds), **_billing(_add_usage(go, ds)))]
    summary = _provider_summary(runs)
    assert summary["provider"] == "mixed" and summary["provider_switched_runs"] == 1
    assert summary["quota_usd"] == 1.0
    assert summary["by_provider"][OPENCODE]["calls"] == 2 and summary["by_provider"][DEEPSEEK]["calls"] == 2
    assert summary["cost_cny_idle"] == 2.0


def test_report_summary_without_provider_info():
    summary = _provider_summary([Transcript()])
    assert summary["provider"] is None and summary["by_provider"] == {} and summary["quota_usd"] == 0


def test_priced_providers_does_not_price_go():
    priced = priced_providers({OPENCODE: {"inputTokens": 1_000_000}, DEEPSEEK: {"inputTokens": 1_000_000}})
    assert priced[OPENCODE]["costCny"] == 0
    assert priced[DEEPSEEK]["costCny"] == 2 and priced[DEEPSEEK]["costCnyIdle"] == 1


# ---- 评审 ----


def _judge_response(content='{"reason": "可以", "score": 5}', usage=None):
    return httpx.Response(200, json={
        "id": "x", "object": "chat.completion", "created": 1, "model": "m",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        "usage": usage or GO_USAGE})


@pytest.fixture
def judge_env(monkeypatch):
    monkeypatch.setenv("OPENCODE_API_KEY", "go-secret")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-secret")
    monkeypatch.setenv("OPENCODE_BASE_URL", "http://go.test/v1")
    monkeypatch.setenv("EVAL_JUDGE_BASE_URL", "http://ds.test")
    monkeypatch.setenv("EVAL_USER_SIM_BASE_URL", "http://ds.test")
    monkeypatch.setenv("MODEL_SESSION_ID", "eval-run")


def _score(tmp_path):
    (tmp_path / "rubric.md").write_text("细则")
    return judge_module.from_env().score("rubric.md", ["问"], [], "答", root=tmp_path)


def test_judge_prefers_go_and_records_quota(api, judge_env, tmp_path):
    _, go, ds = api
    go.mock(return_value=_judge_response())
    result = _score(tmp_path)
    assert result.score == 5 and ds.call_count == 0
    assert result.usage.providers[OPENCODE]["quotaUsd"] == 0.006
    request = go.calls.last.request
    assert request.headers["x-opencode-session"] == "eval-run" and request.headers["user-agent"] == "kurumistock-eval"
    assert json.loads(request.content)["model"] == "deepseek-v4.1-flash"


def test_judge_falls_back_on_provider_failure(api, judge_env, tmp_path):
    _, go, ds = api
    go.mock(return_value=httpx.Response(429, json={"error": {"message": "quota"}}))
    ds.mock(return_value=_judge_response(usage=DS_USAGE))
    result = _score(tmp_path)
    assert result.score == 5 and go.call_count == 2 and ds.call_count == 1
    assert list(result.usage.providers) == [DEEPSEEK] and result.usage.providers[DEEPSEEK]["costCny"] == 10
    assert ds.calls.last.request.headers["authorization"] == "Bearer ds-secret"
    assert "x-opencode-session" not in ds.calls.last.request.headers


def test_judge_falls_back_on_upstream_400(api, judge_env, tmp_path):
    """来自 DeepSeek 审阅：评审的切换规则也要覆盖 Go 的 400 + server_error。"""
    _, go, ds = api
    go.mock(return_value=httpx.Response(400, json={"error": {"type": "server_error", "message": "Upstream"}}))
    ds.mock(return_value=_judge_response(usage=DS_USAGE))
    assert _score(tmp_path).score == 5
    assert go.call_count == 1 and ds.call_count == 1


def test_judge_does_not_fall_back_on_request_error(api, judge_env, tmp_path):
    _, go, ds = api
    go.mock(return_value=httpx.Response(400, json={"error": {"type": "invalid", "message": "bad"}}))
    with pytest.raises(JudgeError):
        _score(tmp_path)
    assert go.call_count == 1 and ds.call_count == 0


def test_judge_does_not_fall_back_on_unparseable_output(api, judge_env, tmp_path):
    _, go, ds = api
    go.mock(return_value=_judge_response(content="不是 JSON"))
    with pytest.raises(JudgeError) as e:
        _score(tmp_path)
    assert go.call_count == 2 and ds.call_count == 0
    assert e.value.usage.providers[OPENCODE]["calls"] == 2


def test_judge_keeps_usage_of_failed_fallback(api, judge_env, tmp_path):
    _, go, ds = api
    go.mock(side_effect=[httpx.Response(500, json={"error": {"message": "x"}}),
                         httpx.Response(500, json={"error": {"message": "x"}})])
    ds.mock(return_value=_judge_response(content="不是 JSON", usage=DS_USAGE))
    with pytest.raises(JudgeError) as e:
        _score(tmp_path)
    assert e.value.usage.providers[DEEPSEEK]["calls"] == 2


# ---- 用户模拟器 ----


def _sim_spec():
    return UserSim(instructions="问价格", max_turns=3)


def test_simulator_prefers_go_then_falls_back(api, judge_env):
    _, go, ds = api
    go.mock(return_value=httpx.Response(429, json={"error": {"message": "quota"}}))
    ds.mock(return_value=_judge_response(content="价格多少", usage=DS_USAGE))
    reply_ = user_sim.from_env().simulator(_sim_spec(), [])
    assert reply_.text == "价格多少" and go.call_count == 2 and ds.call_count == 1
    assert list(reply_.usage.providers) == [DEEPSEEK]
    assert go.calls.last.request.headers["x-opencode-session"] == "eval-run"
    assert "x-opencode-session" not in ds.calls.last.request.headers


def test_drift_checker_uses_go_and_records_quota(api, judge_env):
    _, go, ds = api
    go.mock(return_value=_judge_response(content='{"drifted": false, "reason": "没跑偏"}'))
    verdict = user_sim.from_env().check_drift(_sim_spec(), [TurnRecord(user="u")])
    assert verdict.drifted is False and ds.call_count == 0
    assert verdict.usage.providers[OPENCODE]["quotaUsd"] == 0.006


def test_simulator_does_not_fall_back_on_request_error(api, judge_env):
    _, go, ds = api
    go.mock(return_value=httpx.Response(400, json={"error": {"type": "invalid", "message": "bad"}}))
    with pytest.raises(JudgeError):
        user_sim.from_env().simulator(_sim_spec(), [])
    assert go.call_count == 1 and ds.call_count == 0


def test_user_sim_needs_a_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(JudgeError, match="OPENCODE_API_KEY"):
        user_sim.from_env()


def test_merge_transcripts_keeps_provider_billing():
    go, ds = _done_usage(OPENCODE, inputTokens=1, quotaUsd=0.5), _done_usage(DEEPSEEK, inputTokens=1_000_000)
    merged = merge_transcripts(Transcript(usage=go, **_billing(go)), Transcript(usage=ds, **_billing(ds)))
    assert merged.provider == "mixed" and merged.quota_usd == 0.5 and merged.provider_switched is True
    assert merged.cost_cny == 2 and merged.cost_cny_idle == 1
    assert set(merged.usage.providers) == {OPENCODE, DEEPSEEK}


# ---- 审阅脚本 ----


def _review_script():
    path = Path(__file__).resolve().parents[2] / "scripts" / "deepseek_review.py"
    spec = importlib.util.spec_from_file_location("deepseek_review", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Reply:
    """urlopen 的响应：按行迭代的 SSE。"""

    def __init__(self, lines):
        self._lines = lines

    def __iter__(self):
        return iter(self._lines)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def _sse_lines(*chunks):
    return [f"data: {json.dumps(c)}\n".encode() for c in chunks] + [b"data: [DONE]\n"]


def _http_error(code, body):
    import io

    return urllib.error.HTTPError("http://x", code, "err", {}, io.BytesIO(body.encode()))


def _review(monkeypatch, *outcomes, env=None):
    review = _review_script()
    seen = []

    def fake(request, timeout):
        seen.append(request)
        item = outcomes[len(seen) - 1]
        if isinstance(item, Exception):
            raise item
        return _Reply(item)

    monkeypatch.setattr(review.urllib.request, "urlopen", fake)
    configured = review.providers(env if env is not None else {"OPENCODE_API_KEY": "go", "DEEPSEEK_API_KEY": "ds"})
    return review, configured, seen


OK_REVIEW = _sse_lines({"model": "m", "choices": [{"delta": {"content": "无"}, "finish_reason": None}]},
                       {"model": "m", "choices": [{"delta": {}, "finish_reason": "stop"}]},
                       {"model": "m", "choices": [], "usage": {"prompt_tokens": 1}})


def test_review_prefers_go(monkeypatch):
    review, configured, seen = _review(monkeypatch, OK_REVIEW)
    provider, response = review.complete(configured, [])
    assert provider["name"] == "OpenCode Go"
    assert response == {"model": "m", "usage": {"prompt_tokens": 1},
                        "choices": [{"finish_reason": "stop", "message": {"content": "无"}}]}
    assert json.loads(seen[0].data)["stream"] is True
    assert seen[0].full_url == review.OPENCODE_URL
    assert json.loads(seen[0].data)["model"] == "deepseek-v4.1-flash"
    assert seen[0].get_header("User-agent") == "kurumistock-review"
    assert seen[0].get_header("X-opencode-session").startswith("review-")


@pytest.mark.parametrize("failure", [
    urllib.error.URLError("连不上"), TimeoutError(), ConnectionResetError(), http.client.IncompleteRead(b""),
    _http_error(401, "{}"), _http_error(403, "{}"),
    _http_error(429, "{}"), _http_error(502, "{}"),
    _http_error(400, '{"error":{"type":"server_error","message":"Upstream request failed"}}'),
], ids=["network", "timeout", "reset", "incomplete", "401", "403", "429", "502", "400-upstream"])
def test_review_falls_back(monkeypatch, failure):
    review, configured, seen = _review(monkeypatch, failure, OK_REVIEW)
    provider, _ = review.complete(configured, [])
    assert provider["name"] == "DeepSeek" and seen[1].full_url == review.DEEPSEEK_URL
    assert seen[1].get_header("Authorization") == "Bearer ds"
    assert seen[1].get_header("X-opencode-session") is None


def test_review_falls_back_on_invalid_json(monkeypatch):
    """来自 DeepSeek 审阅：200 但响应体不是 JSON，不能直接带 traceback 退出。"""
    review, configured, _ = _review(monkeypatch, [b"data: not json\n"], OK_REVIEW)
    provider, _ = review.complete(configured, [])
    assert provider["name"] == "DeepSeek"


@pytest.mark.parametrize("broken", [
    _sse_lines({"model": "m", "choices": [{"delta": {"content": "半句"}, "finish_reason": None}]})[:-1],
    _sse_lines({"error": {"type": "server_error", "message": "x"}}),
], ids=["cut-off", "error-in-stream"])
def test_review_falls_back_when_stream_breaks(monkeypatch, broken):
    review, configured, _ = _review(monkeypatch, broken, OK_REVIEW)
    provider, response = review.complete(configured, [])
    assert provider["name"] == "DeepSeek" and response["choices"][0]["message"]["content"] == "无"


def test_review_does_not_fall_back_on_request_error(monkeypatch):
    review, configured, seen = _review(monkeypatch, _http_error(400, '{"error":{"type":"invalid"}}'))
    with pytest.raises(SystemExit):
        review.complete(configured, [])
    assert len(seen) == 1


def test_review_single_key_and_no_key(monkeypatch):
    review, configured, seen = _review(monkeypatch, OK_REVIEW, env={"DEEPSEEK_API_KEY": "ds"})
    assert [p["name"] for p in configured] == ["DeepSeek"]
    assert review.providers({}) == []
