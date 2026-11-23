import json

import httpx
import pytest

from app.auth import CurrentUser
from app.chat import ChatService
from app.context_policy import EXTERNAL_ANSWER_PLACEHOLDER
from app.graph.turn import CONTINUE_PROMPT, TurnLimits
from app.kurumi.client import KurumiClient
from app.memory import ConversationStore
from app.model import ModelError
from app.prompts import Prompt
from app.tools.registry import ToolExecutor
from app.tracing import NoopTracer
from tests.conftest import TEST_SERVICE_TOKEN, FakeModel, reply

pytestmark = pytest.mark.anyio
USER = CurrentUser(1001, "eval_alice", False, "alice-jwt")
POSITIONS = {"items": [{"stockNumber": "000001", "stockName": "平安银行", "quantity": 1000, "costPrice": 10.5,
                        "costValue": 10500, "lastPrice": 11.2, "marketValue": 11200, "priceTime": None,
                        "unrealizedPnl": 700, "unrealizedPnlPct": 6.67}]}


def java(request: httpx.Request) -> httpx.Response:
    assert request.headers["Authorization"] == "Bearer alice-jwt"
    if request.url.path.endswith("/positions"):
        return httpx.Response(200, json=POSITIONS)
    return httpx.Response(404, json={"type": "about:blank", "title": "Not Found", "status": 404,
                                     "code": "stock_not_found"})


@pytest.fixture
async def make_service():
    async with httpx.AsyncClient(base_url="http://kurumi.test", transport=httpx.MockTransport(java)) as http:
        def make(model, limits=None, memory=None):
            return ChatService(model, ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN)),
                               memory or ConversationStore(), Prompt("system", 7, "系统提示"), NoopTracer(),
                               limits or TurnLimits())
        yield make


async def collect(service, text="我的平安银行浮盈多少？", cid=None):
    return [e async for e in service.turn(USER, text, cid)]


async def test_tool_round_trip_and_event_order(make_service):
    model = FakeModel(reply("", ("get_positions", {})), reply("浮盈 700 元。"))
    events = await collect(make_service(model))
    assert [e["type"] for e in events] == ["meta", "tool_call", "tool_result", "delta", "done"]
    assert events[0]["prompt"] == "system@7"
    done = events[-1]
    assert done["answer"] == "浮盈 700 元。" and done["stop"] == "answered"
    assert done["toolCalls"] == [{"name": "get_positions", "args": {}, "ok": True, "error": None}]
    assert done["usage"] == {"inputTokens": 200, "outputTokens": 40, "cachedTokens": 0}
    # 第二次调模型时带上了工具结果
    tool_message = model.calls[1][0][-1]
    assert (tool_message["role"], tool_message["tool_call_id"]) == ("tool", "call_0")
    assert json.loads(tool_message["content"]) == POSITIONS


async def test_memory_keeps_only_conversation_text_not_tool_results(make_service):
    memory = ConversationStore()
    service = make_service(FakeModel(reply("", ("get_positions", {})), reply("浮盈 700 元。"), reply("不客气")),
                           memory=memory)
    cid = (await collect(service))[0]["conversationId"]
    stored = memory.history(USER.user_id, cid)
    assert [(m.role, m.content) for m in stored] == [("user", "我的平安银行浮盈多少？"),
                                                   ("assistant", EXTERNAL_ANSWER_PLACEHOLDER)]
    await collect(service, "谢谢", cid)
    second_call_messages = service.model.calls[-1][0]
    # 工具调用记录在会话历史之后（保住「系统提示词 + 历史」这段可复用的请求前缀）
    assert [m["role"] for m in second_call_messages] == ["system", "user", "assistant", "system", "user"]
    assert "get_positions" in second_call_messages[3]["content"]
    assert "10.5" not in json.dumps(second_call_messages, ensure_ascii=False)


async def test_tool_calls_are_capped_per_turn(make_service):
    many = [("get_positions", {})] * 10
    model = FakeModel(reply("", *many), reply("够了"))
    events = await collect(make_service(model, TurnLimits(max_tool_calls=8)))
    done = events[-1]
    assert len(done["toolCalls"]) == 8
    assert sum(e["type"] == "tool_call" for e in events) == 8
    limited = [e for e in events if e["type"] == "tool_result" and e["error"] == "tool_limit_reached"]
    assert len(limited) == 2
    # 超出的两次返回 tool_limit_reached，之后不再给模型工具
    tool_messages = [m for m in model.calls[1][0] if m["role"] == "tool"]
    assert [json.loads(m["content"]).get("error") for m in tool_messages[-2:]] == ["tool_limit_reached"] * 2
    assert model.calls[1][1] is None


async def test_tool_calls_after_the_cap_are_ignored(make_service):
    model = FakeModel(reply("", ("get_positions", {})), reply("答", ("get_positions", {})))
    done = (await collect(make_service(model, TurnLimits(max_tool_calls=1))))[-1]
    assert done["answer"] == "答" and len(done["toolCalls"]) == 1 and len(model.calls) == 2


async def test_output_tokens_are_capped_per_turn(make_service):
    model = FakeModel(reply("", ("get_positions", {}), output_tokens=3000), reply("答", output_tokens=1096))
    done = (await collect(make_service(model, TurnLimits(max_output_tokens=4096))))[-1]
    assert [c[2] for c in model.calls] == [4096, 1096]
    assert done["stop"] == "answered"


async def test_turn_stops_when_output_budget_is_used_up(make_service):
    model = FakeModel(reply("", ("get_positions", {}), output_tokens=4096))
    done = (await collect(make_service(model)))[-1]
    assert done["stop"] == "output_limit" and len(model.calls) == 1


async def test_truncated_answer_reports_output_limit(make_service):
    # 真实模型收到 length 时单次输出已经打满 4096；任务输出预算默认也是 4096，所以不会续写
    model = FakeModel(reply("一半", output_tokens=4096, finish_reason="length"))
    done = (await collect(make_service(model)))[-1]
    assert done["stop"] == "output_limit" and done["answer"] == "一半"
    assert len(model.calls) == 1


async def test_tool_error_code_goes_back_to_model(make_service):
    model = FakeModel(reply("", ("get_realtime_quote", {"stockNumber": "999999"})), reply("没有这只股票"))
    events = await collect(make_service(model))
    result = next(e for e in events if e["type"] == "tool_result")
    assert result == {"type": "tool_result", "name": "get_realtime_quote", "ok": False, "error": "stock_not_found"}


async def test_malformed_tool_arguments_are_reported_to_model(make_service):
    from app.model import ModelResponse, ModelToolCall

    bad = ModelResponse("", [ModelToolCall("c1", "get_positions", "{not json")], finish_reason="tool_calls")
    model = FakeModel(bad, reply("抱歉"))
    events = await collect(make_service(model))
    assert not any(e["type"] == "tool_call" for e in events)
    assert json.loads(model.calls[1][0][-1]["content"])["error"] == "invalid_arguments"


async def test_model_failure_ends_with_error_event_and_is_not_remembered(make_service):
    memory = ConversationStore()
    events = await collect(make_service(FakeModel(ModelError("boom")), memory=memory))
    assert events[-1] == {"type": "error", "code": "model_error"}
    assert memory.history(USER.user_id, events[0]["conversationId"]) == []


async def test_tool_results_are_not_sent_to_tracing(make_service):
    class Recorder:
        def __init__(self):
            self.inputs = []

        def turn(self, **_):
            return self

        def child(self, name, kind, **fields):
            self.inputs.append(fields.get("input"))
            return self

        def end(self, **_):
            pass

    service = make_service(FakeModel(reply("", ("get_positions", {})), reply("浮盈 700 元。")))
    service.tracer = Recorder()
    await collect(service)
    traced = json.dumps(service.tracer.inputs, ensure_ascii=False)
    assert "10.5" not in traced and "平安银行\",\"quantity" not in traced
    assert "[工具结果不写进追踪]" in traced


class SpanRecorder:
    """记录追踪的开始和结束。"""

    def __init__(self):
        self.started, self.ended = [], []

    def turn(self, **_):
        self.started.append("turn")
        return _Span(self, "turn")


class _Span:
    def __init__(self, rec, name):
        self.rec, self.name = rec, name

    def child(self, name, kind, **_):
        self.rec.started.append(name)
        return _Span(self.rec, name)

    def end(self, **fields):
        self.rec.ended.append((self.name, fields.get("level")))


async def test_every_span_is_ended_when_the_model_fails(make_service):
    service = make_service(FakeModel(reply("", ("get_positions", {})), ModelError("boom")))
    service.tracer = SpanRecorder()
    await collect(service)
    rec = service.tracer
    assert sorted(rec.started) == sorted(name for name, _ in rec.ended)
    assert ("model", "ERROR") in rec.ended and ("turn", "ERROR") in rec.ended


async def test_failure_before_the_model_is_called_still_ends_with_error_event(make_service):
    class BrokenMemory(ConversationStore):
        def history(self, user_id, conversation_id):
            raise RuntimeError("store down")

    service = make_service(FakeModel(), memory=BrokenMemory())
    service.tracer = SpanRecorder()
    events = await collect(service)
    assert [e["type"] for e in events] == ["meta", "error"] and events[-1]["code"] == "internal"
    assert service.tracer.ended == [("turn", "ERROR")]


async def test_turn_span_ends_when_the_client_disconnects(make_service):
    service = make_service(FakeModel(reply("你好")))
    service.tracer = SpanRecorder()
    stream = service.turn(USER, "hi", None)
    await stream.__anext__()  # meta
    await stream.__anext__()  # 第一段文字
    await stream.aclose()
    assert service.tracer.ended[-1] == ("turn", "WARNING")


async def test_content_filter_is_reported(make_service):
    done = (await collect(make_service(FakeModel(reply("", finish_reason="content_filter")))))[-1]
    assert done["stop"] == "filtered"


async def test_tokens_are_charged_even_when_the_turn_fails(make_service):
    from app.quota import DailyTokenBudget

    service = make_service(FakeModel(reply("", ("get_positions", {}), input_tokens=300, output_tokens=50),
                                     ModelError("boom")))
    service.budget = DailyTokenBudget(1000, 1000)
    events = await collect(service)
    assert events[-1]["code"] == "model_error" and await service.budget.used(USER.user_id) == 350


async def test_budget_exhausted_mid_turn_ends_with_its_own_code(make_service):
    from app.budget import BUDGET_DAILY_EXHAUSTED, BudgetExhausted

    service = make_service(FakeModel(reply("", ("get_positions", {})), BudgetExhausted(BUDGET_DAILY_EXHAUSTED)))
    events = await collect(service)
    assert events[-1] == {"type": "error", "code": BUDGET_DAILY_EXHAUSTED}


class SlowModel:
    """先流出一段文字、再等一会儿才结束的模型，用来测任务墙钟预算。"""

    name = "slow-model"

    async def stream(self, messages, tools, max_tokens):
        import asyncio

        from app.model import ModelResponse, ModelUsage, TextDelta

        yield TextDelta("慢")
        await asyncio.sleep(0.5)
        yield ModelResponse("慢", [], ModelUsage(10, 5, 0), "stop")


class SlowTools:
    """执行很慢的工具桩，用来测工具节点的墙钟检查。"""

    async def execute(self, name, args, user, origin=None):
        import asyncio

        await asyncio.sleep(0.5)
        raise AssertionError("墙钟超时后不应该执行完这个工具")


async def test_task_total_token_budget_ends_with_error(make_service):
    model = FakeModel(reply("", ("get_positions", {}), input_tokens=100, output_tokens=20),
                      reply("", ("get_positions", {}), input_tokens=300, output_tokens=300))
    events = await collect(make_service(model, TurnLimits(max_total_tokens=600)))
    assert events[-1] == {"type": "error", "code": "task_budget_exhausted"}
    assert len(model.calls) == 2


async def test_task_token_budget_too_small_does_not_start_another_call(make_service):
    model = FakeModel(reply("", ("get_positions", {}), input_tokens=100, output_tokens=20))
    events = await collect(make_service(model, TurnLimits(max_total_tokens=200)))
    # 第一次调用用掉 120，剩余 80 < MIN_MODEL_CALL_TOKENS，不再发起注定超预算的第二次调用
    assert events[-1] == {"type": "error", "code": "task_budget_exhausted"}
    assert len(model.calls) == 1


async def test_task_wall_clock_ends_with_error(make_service):
    events = await collect(make_service(SlowModel(), TurnLimits(wall_clock_s=0.2)))
    assert events[-1] == {"type": "error", "code": "task_timeout"}
    assert any(e["type"] == "delta" for e in events)


async def test_task_wall_clock_covers_tool_execution(make_service):
    service = make_service(FakeModel(reply("", ("get_positions", {}))), TurnLimits(wall_clock_s=0.2))
    service.tools = SlowTools()
    events = await collect(service)
    assert events[-1] == {"type": "error", "code": "task_timeout"}
    assert not any(e["type"] == "tool_result" for e in events)


async def test_task_output_budget_caps_each_model_request(make_service):
    model = FakeModel(reply("答", output_tokens=50))
    done = (await collect(make_service(model, TurnLimits(max_output_tokens=4096,
                                                         max_task_output_tokens=200))))[-1]
    assert model.calls[0][2] == 200 and done["stop"] == "answered"


async def test_unlimited_task_output_uses_single_response_cap(make_service):
    model = FakeModel(reply("", ("get_positions", {}), output_tokens=3000),
                      reply("答", output_tokens=50))
    done = (await collect(make_service(model, TurnLimits(max_output_tokens=4096,
                                                         max_task_output_tokens=None))))[-1]
    # 任务输出不限时，每次模型响应只受单次响应上限约束
    assert [c[2] for c in model.calls] == [4096, 4096]
    assert done["stop"] == "answered"


async def test_task_budget_exhaustion_does_not_write_memory(make_service):
    memory = ConversationStore()
    model = FakeModel(reply("", ("get_positions", {}), input_tokens=100, output_tokens=20),
                      reply("", ("get_positions", {}), input_tokens=300, output_tokens=300))
    events = await collect(make_service(model, TurnLimits(max_total_tokens=600), memory=memory))
    assert events[-1]["code"] == "task_budget_exhausted"
    assert memory.history(USER.user_id, events[0]["conversationId"]) == []


# ---- M1-B：纯文本自动续写 ----


def _truncated(text, output_tokens=4096):
    return reply(text, output_tokens=output_tokens, finish_reason="length")


async def test_length_is_continued_until_the_task_output_budget_is_used(make_service):
    model = FakeModel(_truncated("第一段。"), _truncated("第二段。"), _truncated("第三段。"),
                      reply("最后一段。", output_tokens=4096))
    events = await collect(make_service(model, TurnLimits(max_task_output_tokens=16384)))
    done = events[-1]
    assert done["stop"] == "answered" and len(model.calls) == 4
    assert done["answer"] == "第一段。第二段。第三段。最后一段。"
    assert done["usage"]["outputTokens"] == 16384
    # 一次逻辑任务只有一个终结事件
    assert sum(e["type"] in ("done", "error") for e in events) == 1
    # 续写段没有重复内容，拼起来就是完整回答
    assert "".join(e["text"] for e in events if e["type"] == "delta") == done["answer"]


async def test_truncated_tool_calls_are_discarded_not_executed(make_service):
    from app.model import ModelResponse, ModelToolCall, ModelUsage

    truncated = ModelResponse("先看看持仓", [ModelToolCall("call_0", "get_positions", '{"stockNumber')],
                              ModelUsage(100, 4096, 0), "length")
    model = FakeModel(truncated, reply("不应答"))
    events = await collect(make_service(model, TurnLimits(max_task_output_tokens=16384)))
    done = events[-1]
    # 工具调用（参数）被截断：丢弃，不执行半截调用，也不拿它去继续生成
    assert done["stop"] == "output_limit" and done["toolCalls"] == []
    assert not any(e["type"] in ("tool_call", "tool_result") for e in events)
    assert len(model.calls) == 1


async def test_default_budget_never_continues_even_if_usage_is_below_the_cap(make_service):
    # 能否续写由「任务输出上限 > 单次响应上限」决定，不依赖供应商上报的 output_tokens
    model = FakeModel(_truncated("一半", output_tokens=10), reply("另一半", output_tokens=10))
    done = (await collect(make_service(model)))[-1]
    assert done["stop"] == "output_limit" and done["answer"] == "一半"
    assert len(model.calls) == 1


async def test_tool_call_after_cap_without_text_is_not_answered(make_service):
    # 工具额度用尽后模型只返回了被忽略的工具调用、又没有文字：不能当成 answered 的空回答
    model = FakeModel(reply("", ("get_positions", {})), reply("", ("get_positions", {})))
    events = await collect(make_service(model, TurnLimits(max_tool_calls=1)))
    assert events[-1] == {"type": "error", "code": "model_error"}
    assert sum(e["type"] == "tool_call" for e in events) == 1


async def test_continuation_request_does_not_offer_tools(make_service):
    model = FakeModel(_truncated("第一段。"), reply("第二段。", output_tokens=100))
    await collect(make_service(model, TurnLimits(max_task_output_tokens=16384)))
    assert model.calls[0][1] is not None  # 第一次调用照常提供工具
    assert model.calls[1][1] is None       # 续写请求不提供工具


async def test_tool_call_during_continuation_is_ignored(make_service):
    from app.model import ModelResponse, ModelToolCall, ModelUsage

    sneaky = ModelResponse("", [ModelToolCall("call_9", "get_positions", "{}")], ModelUsage(100, 10, 0),
                           "tool_calls")
    model = FakeModel(_truncated("第一段。"), sneaky)
    events = await collect(make_service(model, TurnLimits(max_task_output_tokens=16384)))
    done = events[-1]
    assert done["stop"] == "output_limit" and done["answer"] == "第一段。"
    assert not any(e["type"] in ("tool_call", "tool_result") for e in events)


async def test_continuation_strips_repeated_text(make_service):
    first = "这是第一段内容，结束于第二句话的末尾。"
    second = "第二句话的末尾。第二段内容。"
    model = FakeModel(_truncated(first), reply(second, output_tokens=100))
    events = await collect(make_service(model, TurnLimits(max_task_output_tokens=16384)))
    done = events[-1]
    assert done["answer"] == "这是第一段内容，结束于第二句话的末尾。第二段内容。"
    assert "".join(e["text"] for e in events if e["type"] == "delta") == done["answer"]


async def test_continuation_stops_when_nothing_new_is_generated(make_service):
    repeated = "这是一段会被重复的文字。"
    model = FakeModel(_truncated(repeated), reply(repeated, output_tokens=10, finish_reason="length"))
    done = (await collect(make_service(model, TurnLimits(max_task_output_tokens=16384))))[-1]
    # 续写段整段重复：没有新内容就收尾，不空转
    assert done["stop"] == "output_limit" and done["answer"] == repeated
    assert len(model.calls) == 2


async def test_continuation_after_tool_call_keeps_a_single_answer(make_service):
    model = FakeModel(reply("", ("get_positions", {})),
                      _truncated("持仓分析第一段。"), reply("持仓分析第二段。", output_tokens=100))
    events = await collect(make_service(model, TurnLimits(max_task_output_tokens=16384)))
    done = events[-1]
    assert done["stop"] == "answered" and done["answer"] == "持仓分析第一段。持仓分析第二段。"
    assert [e["type"] for e in events if e["type"] in ("tool_call", "tool_result")] == ["tool_call", "tool_result"]


async def test_continuation_instruction_is_not_written_to_memory(make_service):
    memory = ConversationStore()
    model = FakeModel(_truncated("第一段。"), reply("第二段。", output_tokens=100))
    events = await collect(make_service(model, TurnLimits(max_task_output_tokens=16384), memory=memory))
    stored = memory.history(USER.user_id, events[0]["conversationId"])
    assert [(m.role, m.content) for m in stored] == [("user", "我的平安银行浮盈多少？"),
                                                     ("assistant", "第一段。第二段。")]
    # 续写指令只用于构造模型输入，不进会话记忆
    assert CONTINUE_PROMPT not in json.dumps([m.content for m in stored], ensure_ascii=False)
    assert "继续写" in json.dumps(model.calls[1][0], ensure_ascii=False)


async def test_continuation_rounds_are_capped(make_service):
    model = FakeModel(*(_truncated(f"段{i}。", output_tokens=10) for i in range(17)))
    done = (await collect(make_service(model, TurnLimits(max_task_output_tokens=None))))[-1]
    # 任务输出不限时也有兜底：首次 + MAX_CONTINUATIONS=16 次续写后收尾
    assert done["stop"] == "output_limit" and len(model.calls) == 1 + 16


async def test_unknown_finish_reason_is_not_answered(make_service):
    done = (await collect(make_service(
        FakeModel(reply("文字", finish_reason="insufficient_system_resource")))))[-1]
    assert done == {"type": "error", "code": "model_error"}


async def test_empty_model_response_is_not_answered(make_service):
    from app.model import ModelResponse, ModelUsage

    done = (await collect(make_service(FakeModel(ModelResponse("", [], ModelUsage(10, 0, 0), None)))))[-1]
    assert done == {"type": "error", "code": "model_error"}


def test_continuation_dedup_helpers():
    from app.graph.turn import _longest_overlap, _strip_repeated_prefix

    assert _longest_overlap("一二三四五六七八", "一二三四五六七八九十") == 8
    assert _strip_repeated_prefix("一二三四五六七八", "一二三四五六七八九十") == "九十"
    # 重叠太短更像正常衔接，不删
    assert _strip_repeated_prefix("一二三四五六七八", "八九十") == "八九十"


# ---- M1-C：工具结果结构化压缩 ----


def _big_positions(count=200):
    return {"items": [{"stockNumber": f"{i:06d}", "stockName": f"股票{i}", "quantity": 1,
                       "costPrice": 10, "costValue": 10, "lastPrice": 10, "marketValue": 10,
                       "priceTime": None, "unrealizedPnl": 0, "unrealizedPnlPct": 0} for i in range(count)]}


async def test_large_tool_result_is_compacted_before_the_model():
    async with httpx.AsyncClient(
            base_url="http://kurumi.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=_big_positions()))) as http:
        model = FakeModel(reply("", ("get_positions", {})), reply("共 200 只"))
        service = ChatService(model, ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN)), ConversationStore(),
                              Prompt("system", 7, "系统提示"), NoopTracer(),
                              limits=TurnLimits(tool_result_max_chars=1500))
        events = await collect(service)
    tool_message = model.calls[1][0][-1]
    content = tool_message["content"]
    assert len(content) <= 1500
    parsed = json.loads(content)
    assert parsed["_compacted"]["omittedItems"]["items"] > 0
    # tool_call / tool_result 仍然配对，SSE 事件顺序不变
    assert (tool_message["role"], tool_message["tool_call_id"]) == ("tool", "call_0")
    assert events[-1]["answer"] == "共 200 只"
    assert [e["type"] for e in events] == ["meta", "tool_call", "tool_result", "delta", "done"]


class _ToolMetaSpan:
    def __init__(self, records, name):
        self._records, self._name = records, name

    def child(self, name, kind, **_):
        return _ToolMetaSpan(self._records, name)

    def end(self, **fields):
        if "metadata" in fields:
            self._records.append((self._name, fields["metadata"]))


class ToolMetaRecorder:
    def __init__(self):
        self.records = []

    def turn(self, **_):
        return _ToolMetaSpan(self.records, "turn")


async def test_compaction_reports_original_and_kept_sizes_to_tracing():
    recorder = ToolMetaRecorder()
    async with httpx.AsyncClient(
            base_url="http://kurumi.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=_big_positions()))) as http:
        service = ChatService(FakeModel(reply("", ("get_positions", {})), reply("答")),
                              ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN)), ConversationStore(),
                              Prompt("system", 7, "系统提示"), recorder,
                              limits=TurnLimits(tool_result_max_chars=1500))
        await collect(service)
    meta = [fields for name, fields in recorder.records if name == "get_positions"]
    assert meta and meta[0]["originalChars"] > meta[0]["resultChars"]


async def test_twenty_tool_calls_with_compaction():
    # M1 验收：20 次工具调用 + 压缩同时生效，每次结果 ≤ 上限且 tool_call/tool_result 配对
    async with httpx.AsyncClient(
            base_url="http://kurumi.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=_big_positions()))) as http:
        model = FakeModel(reply("", *[("get_positions", {})] * 20), reply("够了"))
        service = ChatService(model, ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN)), ConversationStore(),
                              Prompt("system", 7, "系统提示"), NoopTracer(),
                              limits=TurnLimits(max_tool_calls=20, tool_result_max_chars=2000))
        events = await collect(service)
    done = events[-1]
    assert done["stop"] == "answered" and done["answer"] == "够了"
    assert sum(e["type"] == "tool_call" for e in events) == 20
    assert sum(e["type"] == "tool_result" for e in events) == 20
    assert len(done["toolCalls"]) == 20
    # 每个工具结果都压缩到上限内，tool_call_id 一一对应（配对不变）
    tool_messages = [m for m in model.calls[-1][0] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_messages] == [f"call_{i}" for i in range(20)]
    for message in tool_messages:
        assert len(message["content"]) <= 2000
        assert json.loads(message["content"])["_compacted"]["originalChars"] > 2000
    assert model.calls[-1][1] is None


def test_tool_result_limit_has_a_validated_minimum():
    with pytest.raises(ValueError):
        TurnLimits(tool_result_max_chars=500)
