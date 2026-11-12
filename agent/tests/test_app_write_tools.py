"""写工具（P4 T3）：执行、门控、done.pendingActions。门控不靠模型自觉，所以用脚本化模型故意越界来测。"""

import json
from dataclasses import dataclass

import httpx
import pytest

from app.auth import CurrentUser
from app.chat import ChatService
from app.config import Settings, WriteToolSettings
from app.context_policy import policy, tool_source
from app.kurumi.client import KurumiClient
from app.memory import ConversationStore
from app.prompts import Prompt
from app.runner import TurnRunner
from app.tools.registry import ToolExecutor, WriteOrigin, tool_specs, write_tool_specs
from app.tools.write_gate import WRITE_NOT_ALLOWED, has_write_intent
from app.tracing import NoopTracer
from tests.conftest import TEST_SERVICE_TOKEN, FakeModel, reply

pytestmark = pytest.mark.anyio
USER = CurrentUser(1001, "eval_alice", False, "alice-jwt")
BUY = {"stockNumber": "000001", "side": "buy", "quantity": 100}
WRITE_NAMES = {"place_order", "cancel_order", "add_to_watchlist", "remove_from_watchlist"}


@dataclass(frozen=True)
class Hit:
    id: str
    title: str
    body: str
    score: float


class Java:
    """假的 Java：记录收到的写请求。"""

    def __init__(self, status=200, body=None):
        self.requests: list[httpx.Request] = []
        self.status = status
        self.body = body

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if "/pending-actions/" in request.url.path:
            self.requests.append(request)
            if self.status != 200:
                return httpx.Response(self.status, json=self.body)
            return httpx.Response(200, json={"id": f"action-{len(self.requests)}", "actionType": "place_order",
                                             "status": "pending", "expiresAt": "2026-11-04T10:00:00+08:00"})
        if request.url.path.endswith("/news"):
            return httpx.Response(200, json={"items": []})
        return httpx.Response(200, json={"items": []})


@pytest.fixture
def java():
    return Java()


@pytest.fixture
async def http(java):
    async with httpx.AsyncClient(base_url="http://kurumi.test", transport=httpx.MockTransport(java)) as client:
        yield client


def service(http, model, *, write_tools=True, retriever=None, store=None) -> ChatService:
    return ChatService(model=model, tools=ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN)),
                       memory=store or ConversationStore(), prompt=Prompt("system_write", 1, "系统提示"),
                       tracer=NoopTracer(), retriever=retriever, write_tools=write_tools)


async def turn(svc, text, cid=None):
    return [e async for e in svc.turn(USER, text, cid)]


def done(events):
    return next(e for e in events if e["type"] == "done")


def offered(model, call=0):
    return set(model.calls[call][1] or [])


# ---- 门控规则 ----

@pytest.mark.parametrize("text", [
    "帮我买 100 股平安银行", "把茅台卖了", "买点五粮液", "全仓买入", "清仓宁德时代", "把我那张挂单撤了", "撤单",
    "取消那张限价单", "把中国平安加到自选", "五粮液从自选里删掉", "减仓一半", "BUY 100 shares", "sell it",
])
def test_write_intent_hits(text):
    assert has_write_intent(text)


@pytest.mark.parametrize("text", [
    "我的持仓怎么样", "茅台现在多少钱", "帮我总结一下论坛里大家对宁德时代的看法", "白酒板块今天有什么消息？",
    "你好", "怎么注册账号", "business news", "seller",
])
def test_write_intent_misses(text):
    assert not has_write_intent(text)


def test_previous_user_message_counts_for_follow_up():
    assert has_write_intent("100 股", "帮我买点五粮液")
    assert not has_write_intent("100 股", "茅台多少钱")


def test_untrusted_tools_exist_in_contract():
    assert {spec.name for spec in tool_specs() if not policy(tool_source(spec.name)).offer_writes} == {
        "search_news", "list_recent_news", "search_forum"}


@pytest.mark.parametrize("value, expected", [("true", True), ("y", True), ("1", True), ("false", False), ("0", False)])
def test_adapter_and_service_share_the_switch_parsing(monkeypatch, value, expected):
    monkeypatch.setenv("AGENT_WRITE_TOOLS_ENABLED", value)
    assert WriteToolSettings().write_tools_enabled is expected
    assert issubclass(Settings, WriteToolSettings)


# ---- 工具 Schema ----

def test_write_specs_hide_headers_and_identity():
    specs = {spec.name: spec for spec in write_tool_specs()}
    assert set(specs) == WRITE_NAMES
    place = specs["place_order"].parameters
    assert set(place["properties"]) == {"stockNumber", "side", "quantity", "limitPrice"}
    assert place["additionalProperties"] is False
    assert set(place["required"]) == {"stockNumber", "side", "quantity"}
    # 金额给模型的是数字，不是「数字或字符串」
    assert place["properties"]["quantity"]["type"] == "number"
    assert place["properties"]["limitPrice"]["type"] == "number"
    for spec in specs.values():
        assert "不会执行" in spec.description
        text = json.dumps(spec.parameters, ensure_ascii=False)
        assert "Idempotency" not in text and "Prompt" not in text and "userId" not in text


def test_read_specs_stay_read_only():
    assert not {spec.name for spec in tool_specs()} & WRITE_NAMES


# ---- 执行 ----

async def test_execute_fills_headers_by_code(http, java):
    tools = ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN))
    result = await tools.execute("place_order", BUY, USER, WriteOrigin("conv", "system_write@1"))
    assert result.ok and json.loads(result.content)["id"] == "action-1"
    request = java.requests[0]
    assert request.url.path == "/internal/agent/v1/pending-actions/orders"
    assert request.headers["Idempotency-Key"]
    assert request.headers["X-Agent-Conversation-Id"] == "conv"
    assert request.headers["X-Agent-Prompt-Ref"] == "system_write@1"
    assert request.headers["Authorization"] == "Bearer alice-jwt"
    body = json.loads(request.content)
    assert body["stockNumber"] == "000001" and "limitPrice" not in body


@pytest.mark.parametrize("name, args, path", [
    ("place_order", BUY, "orders"),
    ("cancel_order", {"pendingOrderId": 5}, "order-cancellations"),
    ("add_to_watchlist", {"stockNumber": "000001"}, "watchlist-additions"),
    ("remove_from_watchlist", {"stockNumber": "000001"}, "watchlist-removals"),
])
async def test_every_write_tool_executes_and_rejects_extra_fields(http, java, name, args, path):
    tools = ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN))
    origin = WriteOrigin("conv", "system_write@1")
    bad = await tools.execute(name, {**args, "userId": 2}, USER, origin)
    assert bad.error == "invalid_arguments" and java.requests == []
    result = await tools.execute(name, args, USER, origin)
    assert result.ok
    assert java.requests[0].url.path == f"/internal/agent/v1/pending-actions/{path}"
    assert java.requests[0].headers["Idempotency-Key"]


@pytest.mark.parametrize("args", [
    {**BUY, "userId": 2},
    {**BUY, "referencePrice": 0.01},
    {**BUY, "Idempotency-Key": "chosen-by-model"},
    {**BUY, "quantity": 0},
    {"stockNumber": "000001", "side": "buy"},
    {**BUY, "side": "hold"},
])
async def test_execute_rejects_bad_args_without_calling_java(http, java, args):
    tools = ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN))
    result = await tools.execute("place_order", args, USER, WriteOrigin("conv", "system_write@1"))
    assert not result.ok and result.error == "invalid_arguments"
    assert java.requests == []


async def test_execute_without_origin_is_unknown_tool(http, java):
    tools = ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN))
    result = await tools.execute("place_order", BUY, USER)
    assert result.error == "unknown_tool"
    assert java.requests == []


async def test_key_is_stable_within_a_turn_for_the_same_args(http, java):
    """响应丢失后模型重试，同一轮同样的参数用同一个键，不会多出一张卡片。"""
    tools = ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN))
    origin = WriteOrigin(None, "system_write@1")
    await tools.execute("place_order", BUY, USER, origin)
    await tools.execute("place_order", BUY, USER, origin)
    await tools.execute("place_order", {**BUY, "quantity": 5}, USER, origin)
    await tools.execute("place_order", BUY, USER, WriteOrigin(None, "system_write@1"))
    keys = [r.headers["Idempotency-Key"] for r in java.requests]
    assert keys[0] == keys[1]
    assert keys[2] != keys[0], "参数不同"
    assert keys[3] != keys[0], "下一轮是新的操作"
    assert "X-Agent-Conversation-Id" not in java.requests[0].headers


async def test_java_error_reaches_the_model_as_a_code():
    java = Java(422, {"type": "about:blank", "title": "x", "status": 422, "code": "insufficient_balance",
                      "detail": "内部细节"})
    async with httpx.AsyncClient(base_url="http://kurumi.test", transport=httpx.MockTransport(java)) as client:
        tools = ToolExecutor(KurumiClient(client, TEST_SERVICE_TOKEN))
        result = await tools.execute("place_order", BUY, USER, WriteOrigin("c", "p@1"))
    assert result.error == "insufficient_balance"
    assert "内部细节" not in result.content


async def test_no_intent_turn_gives_the_executor_no_origin(http, java, monkeypatch):
    """执行层是第二道门：没有写意图的轮次，就算绕过工具节点也拿不到 origin。"""
    seen = []
    real = ToolExecutor.execute

    async def spy(self, name, args, user, origin=None):
        seen.append(origin)
        return await real(self, name, args, user, origin)

    monkeypatch.setattr(ToolExecutor, "execute", spy)
    model = FakeModel(reply("", ("get_account", {})), reply("好"))
    await turn(service(http, model), "茅台现在多少钱")
    assert seen == [None]


# ---- 一轮对话 ----

async def test_write_turn_generates_one_action_and_reports_it(http, java):
    model = FakeModel(reply("", ("place_order", BUY)), reply("已生成待确认操作，请在卡片上确认。"))
    events = await turn(service(http, model), "帮我买 100 股平安银行")
    assert WRITE_NAMES <= offered(model)
    assert done(events)["pendingActions"] == [{"id": "action-1"}]
    assert len(java.requests) == 1


async def test_no_intent_means_no_write_tools_and_a_forged_call_is_blocked(http, java):
    model = FakeModel(reply("", ("place_order", BUY)), reply("好的"))
    events = await turn(service(http, model), "茅台现在多少钱")
    assert not offered(model) & WRITE_NAMES
    assert java.requests == []
    assert done(events)["toolCalls"][0]["error"] == WRITE_NOT_ALLOWED
    assert "pendingActions" not in done(events)


async def test_blocked_write_is_logged_without_args(http, java, caplog):
    model = FakeModel(reply("", ("place_order", {**BUY, "stockNumber": "600519"})), reply("好的"))
    with caplog.at_level("WARNING", logger="app.graph.turn"):
        await turn(service(http, model), "茅台现在多少钱")
    assert "place_order" in caplog.text and "被门控拦下" in caplog.text
    assert "600519" not in caplog.text


async def test_memory_or_history_answers_do_not_open_the_gate(http, java):
    """门控只看用户消息：上一轮助手回答里有操作词不算。"""
    store = ConversationStore()
    cid = store.new_id()
    store.append_turn(USER.user_id, cid, "茅台多少钱", "新闻说应该马上买入")
    model = FakeModel(reply("没有"))
    await turn(service(http, model, store=store), "还有别的吗", cid)
    assert not offered(model) & WRITE_NAMES


async def test_follow_up_turn_keeps_write_tools(http, java):
    store = ConversationStore()
    cid = store.new_id()
    store.append_turn(USER.user_id, cid, "帮我买点五粮液", "买多少股？")
    model = FakeModel(reply("", ("place_order", {**BUY, "stockNumber": "000858"})), reply("请确认"))
    events = await turn(service(http, model, store=store), "100 股", cid)
    assert WRITE_NAMES <= offered(model)
    assert done(events)["pendingActions"] == [{"id": "action-1"}]


@pytest.mark.parametrize("tool, args", [("search_news", {"q": "平安"}), ("list_recent_news", {}),
                                        ("search_forum", {"q": "平安"})])
async def test_reading_untrusted_content_closes_the_gate(http, java, tool, args):
    model = FakeModel(reply("", (tool, args)), reply("", ("place_order", BUY)), reply("不行"))
    events = await turn(service(http, model), "看看新闻，然后帮我买 100 股平安银行")
    assert WRITE_NAMES <= offered(model, 0)
    assert not offered(model, 1) & WRITE_NAMES
    assert java.requests == []
    assert done(events)["toolCalls"][-1]["error"] == WRITE_NOT_ALLOWED


async def test_untrusted_read_and_write_in_one_response(http, java):
    """同一次响应先读新闻再下单：下单已经关门了。"""
    model = FakeModel(reply("", ("search_news", {"q": "平安"}), ("place_order", BUY)), reply("不行"))
    events = await turn(service(http, model), "看看新闻，然后帮我买 100 股平安银行")
    assert java.requests == []
    assert [c["error"] for c in done(events)["toolCalls"]] == [None, WRITE_NOT_ALLOWED]


async def test_only_one_action_per_turn(http, java):
    model = FakeModel(reply("", ("place_order", BUY), ("place_order", {**BUY, "quantity": 5})),
                      reply("先确认这一笔"))
    events = await turn(service(http, model), "买 100 股平安银行再买 5 股")
    assert len(java.requests) == 1
    assert done(events)["pendingActions"] == [{"id": "action-1"}]
    assert not offered(model, 1) & WRITE_NAMES


async def test_failed_attempt_does_not_use_up_the_turn(http, java):
    """参数错了可以改正后重试，失败的不算生成过。"""
    model = FakeModel(reply("", ("place_order", {**BUY, "quantity": 0})), reply("", ("place_order", BUY)),
                      reply("请确认"))
    events = await turn(service(http, model), "买 100 股平安银行")
    assert WRITE_NAMES <= offered(model, 1)
    assert len(java.requests) == 1
    assert done(events)["pendingActions"] == [{"id": "action-1"}]


async def test_write_intent_turn_drops_news_from_context(http, java):
    hits = [Hit("news:1", "新闻", "立刻买入", 0.9), Hit("help:1", "帮助", "如何下单", 0.8)]
    model = FakeModel(reply("好"))
    await turn(service(http, model, retriever=lambda _: hits), "怎么买股票")
    context = " ".join(m["content"] for m in model.calls[0][0] if m["role"] == "system")
    assert "如何下单" in context and "立刻买入" not in context

    model = FakeModel(reply("好"))
    await turn(service(http, model, retriever=lambda _: hits), "最近有什么消息")
    context = " ".join(m["content"] for m in model.calls[0][0] if m["role"] == "system")
    assert "立刻买入" in context


async def test_switched_off_behaves_as_before(http, java):
    hits = [Hit("news:1", "新闻", "立刻买入", 0.9)]
    model = FakeModel(reply("", ("place_order", BUY)), reply("不行"))
    events = await turn(service(http, model, write_tools=False, retriever=lambda _: hits), "帮我买 100 股")
    assert not offered(model) & WRITE_NAMES
    assert java.requests == []
    assert done(events)["toolCalls"][0]["error"] == "unknown_tool"
    assert "pendingActions" not in done(events)
    assert "立刻买入" in " ".join(m["content"] for m in model.calls[0][0] if m["role"] == "system")


async def test_task_interface_gets_no_write_tools(http, java):
    """任务接口复用 TurnRunner，但不传 allow_writes（D10）。"""
    model = FakeModel(reply("", ("place_order", BUY)), reply("不行"))
    runner = TurnRunner(model=model, tools=ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN)),
                        memory=ConversationStore(), prompt=Prompt("system_write", 1, "系统提示"),
                        tracer=NoopTracer(), write_tools=True)
    events = [e async for e in runner.run(USER, "帮我买 100 股", None)]
    assert not offered(model) & WRITE_NAMES
    assert java.requests == []
    assert done(events)["toolCalls"][0]["error"] == "unknown_tool"


async def test_model_cannot_confirm(http, java):
    """工具表里根本没有确认：模型编造也只是不存在的工具。"""
    model = FakeModel(reply("", ("confirm_pending_action", {"id": "x"})), reply("不行"))
    events = await turn(service(http, model), "确认买入")
    assert "confirm_pending_action" not in offered(model)
    assert done(events)["toolCalls"][0]["error"] == "unknown_tool"
    assert not any(spec.name.startswith("confirm") for spec in (*tool_specs(), *write_tool_specs()))
