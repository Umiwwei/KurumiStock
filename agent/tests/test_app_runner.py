"""TurnRunner（app/runner.py）的测试：与 ChatService 行为一致，以及 M2 的取消语义。"""

import httpx
import pytest

from app.auth import CurrentUser
from app.chat import ChatService
from app.graph.turn import CANCELLED, TurnLimits
from app.kurumi.client import KurumiClient
from app.memory import ConversationStore
from app.prompts import Prompt
from app.quota import DailyTokenBudget
from app.runner import TurnRunner
from app.tools.registry import ToolExecutor
from app.tracing import NoopTracer
from tests.conftest import TEST_SERVICE_TOKEN, FakeModel, reply

pytestmark = pytest.mark.anyio
USER = CurrentUser(1001, "eval_alice", False, "alice-jwt")
POSITIONS = {"items": [{"stockNumber": "000001", "stockName": "平安银行", "quantity": 1000, "costPrice": 10.5,
                        "costValue": 10500, "lastPrice": 11.2, "marketValue": 11200, "priceTime": None,
                        "unrealizedPnl": 700, "unrealizedPnlPct": 6.67}]}
QUESTION = "我的平安银行浮盈多少？"


def java(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/positions"):
        return httpx.Response(200, json=POSITIONS)
    return httpx.Response(404, json={"type": "about:blank", "title": "Not Found", "status": 404,
                                     "code": "stock_not_found"})


@pytest.fixture
async def http():
    async with httpx.AsyncClient(base_url="http://kurumi.test", transport=httpx.MockTransport(java)) as client:
        yield client


def _tools(http: httpx.AsyncClient) -> ToolExecutor:
    return ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN))


def make_runner(http, model, *, memory=None, tracer=None, limits=None, budget=None) -> TurnRunner:
    return TurnRunner(model=model, tools=_tools(http), memory=memory or ConversationStore(),
                      prompt=Prompt("system", 7, "系统提示"), tracer=tracer or NoopTracer(),
                      limits=limits or TurnLimits(), budget=budget)


def make_service(http, model, *, memory=None, tracer=None, limits=None, budget=None) -> ChatService:
    return ChatService(model=model, tools=_tools(http), memory=memory or ConversationStore(),
                       prompt=Prompt("system", 7, "系统提示"), tracer=tracer or NoopTracer(),
                       limits=limits or TurnLimits(), budget=budget)


def scripted() -> FakeModel:
    return FakeModel(reply("", ("get_positions", {})), reply("浮盈 700 元。"))


async def collect(runner, text=QUESTION, cid=None, *, is_cancelled=None):
    return [e async for e in runner.run(USER, text, cid, is_cancelled=is_cancelled)]


async def collect_turn(service, text=QUESTION, cid=None):
    return [e async for e in service.turn(USER, text, cid)]


class SpanRecorder:
    """记录每次 span 结束时的字段。"""

    def __init__(self):
        self.ended = []

    def turn(self, **_):
        return self

    def child(self, name, kind, **_):
        return self

    def end(self, **fields):
        self.ended.append(fields)


def stable(event: dict) -> tuple:
    """只保留稳定字段：将来给事件加耗时/时间戳之类字段时，这条用例不应变脆。"""
    kind = event["type"]
    if kind == "meta":
        return (kind, event["prompt"])
    if kind == "delta":
        return (kind, event["text"])
    if kind == "tool_call":
        return (kind, event["name"], sorted(event["args"].items()))
    if kind == "tool_result":
        return (kind, event["name"], event["ok"], event["error"])
    if kind == "done":
        return (kind, event["answer"], event["stop"], event["usage"], event["toolCalls"])
    return (kind, event.get("code"))


async def test_runner_events_match_chat_service(http):
    # /v1/chat 的 ChatService 现在只是 TurnRunner 的薄壳：同样脚本下事件序列、稳定字段必须一致
    runner_events = await collect(make_runner(http, scripted()))
    service_events = await collect_turn(make_service(http, scripted()))
    assert [e["type"] for e in runner_events] == ["meta", "tool_call", "tool_result", "delta", "done"]
    assert runner_events[-1]["answer"] == "浮盈 700 元。"
    assert [stable(e) for e in runner_events] == [stable(e) for e in service_events]


async def test_cancelled_before_the_start_only_emits_meta_and_error(http):
    model = FakeModel(reply("不应答"))
    memory = ConversationStore()
    events = await collect(make_runner(http, model, memory=memory), is_cancelled=lambda: True)
    assert [e["type"] for e in events] == ["meta", "error"]
    assert events[-1] == {"type": "error", "code": CANCELLED}
    # 模型一次都没调，会话记忆也没写
    assert model.calls == []
    assert memory.history(USER.user_id, events[0]["conversationId"]) == []


async def test_cancel_after_the_first_tool_call_stops_before_the_next_model_call(http):
    model = FakeModel(reply("", ("get_positions", {})), reply("不应答"))
    memory = ConversationStore()
    state = {"cancel": False}
    events = []
    async for event in make_runner(http, model, memory=memory).run(
            USER, QUESTION, None, is_cancelled=lambda: state["cancel"]):
        events.append(event)
        # 第一次工具调用结束后取消：第二次模型调用不应再发起
        if event["type"] == "tool_result":
            state["cancel"] = True
    assert [e["type"] for e in events] == ["meta", "tool_call", "tool_result", "error"]
    assert events[-1] == {"type": "error", "code": CANCELLED}
    assert len(model.calls) == 1
    assert memory.history(USER.user_id, events[0]["conversationId"]) == []


async def test_cancelled_turn_still_ends_the_span_and_charges_used_tokens(http):
    model = FakeModel(reply("", ("get_positions", {})), reply("不应答"))
    tracer, budget = SpanRecorder(), DailyTokenBudget(1000, 1000)
    state = {"cancel": False}
    async for event in make_runner(http, model, tracer=tracer, budget=budget).run(
            USER, QUESTION, None, is_cancelled=lambda: state["cancel"]):
        if event["type"] == "tool_result":
            state["cancel"] = True
    # 取消也走 finally：turn span 正常结束，第一次模型调用消耗的 100+20 token 仍然记账
    assert {k: tracer.ended[-1][k] for k in ("level", "status_message")} == {"level": "WARNING",
                                                                             "status_message": CANCELLED}
    assert tracer.ended[-1]["metadata"]["stop"] == CANCELLED
    assert await budget.used(USER.user_id) == 120


async def test_chat_service_turn_delegates_to_turn_runner(http, monkeypatch):
    service = make_service(http, FakeModel())
    tracer = SpanRecorder()
    service.tracer = tracer
    calls = []

    async def fake_run(self, user, text, conversation_id, *, is_cancelled=None, allow_writes=False):
        calls.append((self, user, text, conversation_id, is_cancelled))
        yield {"type": "meta", "conversationId": "f" * 32, "prompt": "system@7"}

    monkeypatch.setattr(TurnRunner, "run", fake_run)
    events = await collect_turn(service)
    assert len(calls) == 1
    bound, user, text, conversation_id, is_cancelled = calls[0]
    # ChatService.turn 只委托给 TurnRunner；同步 /v1/chat 不传取消检查
    assert (user, text, conversation_id, is_cancelled) == (USER, QUESTION, None, None)
    assert events == [{"type": "meta", "conversationId": "f" * 32, "prompt": "system@7"}]
    # 每次执行用绑定当前依赖的浅副本（构造后替换的 tracer 生效），且不改写共享 runner
    assert bound is not service._runner
    assert bound.tracer is tracer and bound.limits is service.limits
    assert service._runner.tracer is not tracer
    assert bound._graph is service._runner._graph  # 状态图共享，不重建
    assert bound._specs is service._runner._specs


async def test_client_disconnect_still_ends_the_span_and_charges_tokens(http):
    # /v1/chat 客户端断线：ChatService 显式 aclose 内层生成器，runner 的 finally 必须在本次 aclose 里跑完
    service = make_service(http, FakeModel(reply("你好")))
    tracer, budget = SpanRecorder(), DailyTokenBudget(1000, 1000)
    service.tracer, service.budget = tracer, budget
    stream = service.turn(USER, "hi", None)
    await stream.__anext__()  # meta
    await stream.__anext__()  # 第一段文字
    await stream.aclose()
    assert {k: tracer.ended[-1][k] for k in ("level", "status_message")} == {"level": "WARNING",
                                                                             "status_message": "client_disconnected"}
    assert tracer.ended[-1]["metadata"]["stop"] == "client_disconnected"
    assert await budget.used(USER.user_id) == 120


async def test_next_turn_keeps_system_prompt_and_history_as_a_stable_prefix(http):
    # 上一轮调过工具时，「历史轮次的实际工具调用记录」每轮都会变：它必须放在历史之后，
    # 否则系统提示词之后的内容每轮都不同，供应商的上下文缓存复用不到历史
    model = FakeModel(reply("", ("get_positions", {})), reply("浮盈 700 元。"),
                      reply("", ("get_positions", {})), reply("还是 700 元。"), reply("好的。"))
    runner = make_runner(http, model)
    first = await collect(runner)
    cid = first[0]["conversationId"]
    await collect(runner, "再查一次", cid)
    await collect(runner, "谢谢", cid)
    second_turn, third_turn = model.calls[2][0], model.calls[4][0]
    assert [m["role"] for m in second_turn] == ["system", "user", "assistant", "system", "user"]
    assert second_turn[3]["content"].startswith("历史轮次的实际工具调用记录")
    assert '"history_message": 1' in second_turn[3]["content"]
    # 第三轮请求以第二轮的「系统提示词 + 历史」开头：只在后面追加，前缀不变
    assert third_turn[:3] == second_turn[:3]
    assert [m["role"] for m in third_turn] == ["system", "user", "assistant", "user", "assistant", "system", "user"]
    assert third_turn[-1] == {"role": "user", "content": "谢谢"}
