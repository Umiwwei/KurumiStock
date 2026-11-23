"""OTel：Trace 和日志用同一个 ID，span 结构和内容符合约定，指标口径正确。"""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from app.main import create_app
from app.memory import ConversationStore
from app.metrics import AgentMetrics, MeteredModel, instrument_sse, model_operation
from app.model import ModelError, ModelResponse, ModelUsage, TextDelta
from app.otel import MAX_CONTENT_CHARS, OtelTracer, RequestTraceIdGenerator, Telemetry, create_telemetry
from tests.conftest import FakeModel, GrantJava, make_token, reply

pytestmark = pytest.mark.anyio

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
INCOMING = f"00-{TRACE_ID}-00f067aa0ba902b7-01"


def auth():
    return {"Authorization": f"Bearer {make_token(1001)}"}


class RecordingJava:
    def __init__(self):
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json={"items": []})


@pytest.fixture
def spans():
    return InMemorySpanExporter()


@pytest.fixture
def reader():
    return InMemoryMetricReader()


@pytest.fixture
def telemetry(spans, reader):
    provider = TracerProvider(id_generator=RequestTraceIdGenerator())
    provider.add_span_processor(SimpleSpanProcessor(spans))
    meter = MeterProvider(metric_readers=[reader]).get_meter("test")
    return Telemetry(OtelTracer(provider.get_tracer("test")), AgentMetrics(meter), lambda: None)


def points(reader, name):
    """指标名 → 数据点列表；没有记录时为空。"""
    data = reader.get_metrics_data()
    result = []
    for resource in (data.resource_metrics if data else []):
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                if metric.name == name:
                    result.extend(metric.data.data_points)
    return result


def by_name(spans, prefix):
    return [s for s in spans.get_finished_spans() if s.name.startswith(prefix)]


def run_chat(settings, telemetry, *script, java=None, headers=None, message="hi", conversation=None):
    java = java or RecordingJava()
    body = {"message": message, **({"conversationId": conversation} if conversation else {})}
    with TestClient(create_app(settings, transport=httpx.MockTransport(java), model=FakeModel(*script),
                               telemetry=telemetry)) as c:
        response = c.post("/v1/chat", json=body, headers={**auth(), **(headers or {})})
    return response, java


def test_spans_use_the_same_trace_id_as_logs_and_form_a_tree(settings, telemetry, spans):
    response, java = run_chat(settings, telemetry, reply("", ("get_positions", {})), reply("好"),
                              headers={"traceparent": INCOMING})
    assert response.headers["X-Trace-Id"] == TRACE_ID

    finished = spans.get_finished_spans()
    assert {format(s.context.trace_id, "032x") for s in finished} == {TRACE_ID}
    root = by_name(spans, "chat_turn")[0]
    # 真正的根：后端不会显示“父 span 不存在”
    assert root.parent is None
    assert [s.parent.span_id for s in by_name(spans, "chat ")] == [root.context.span_id] * 2
    tool = by_name(spans, "execute_tool")[0]
    assert tool.parent.span_id == root.context.span_id and tool.kind is SpanKind.CLIENT
    # Java 的 span 挂在工具 span 下面
    assert java.requests[0].headers["traceparent"] == f"00-{TRACE_ID}-{format(tool.context.span_id, '016x')}-01"


def test_generation_span_has_genai_attributes(settings, telemetry, spans):
    usage = reply("好", input_tokens=120, output_tokens=7)
    usage.usage.cached_tokens = 100
    usage.first_chunk_s = 0.4
    run_chat(settings, telemetry, usage)
    attributes = by_name(spans, "chat ")[0].attributes
    assert attributes["gen_ai.operation.name"] == "chat"
    assert attributes["gen_ai.request.model"] == "fake-model"
    assert attributes["gen_ai.usage.input_tokens"] == 120
    assert attributes["gen_ai.usage.output_tokens"] == 7
    assert attributes["gen_ai.usage.cache_read.input_tokens"] == 100
    assert attributes["kurumi.time_to_first_chunk_s"] == 0.4
    assert attributes["gen_ai.output.messages"] == "好"


def test_root_span_summarizes_the_turn(settings, telemetry, spans):
    run_chat(settings, telemetry, reply("", ("get_positions", {})), reply("好", input_tokens=50, output_tokens=5))
    attributes = by_name(spans, "chat_turn")[0].attributes
    assert attributes["kurumi.stop"] == "answered"
    assert attributes["kurumi.model_calls"] == 2
    assert attributes["kurumi.tool_calls"] == 1
    assert attributes["kurumi.turn_index"] == 1
    assert attributes["kurumi.time_to_first_delta_s"] > 0
    assert attributes["kurumi.input"] == "hi" and attributes["kurumi.output"] == "好"
    assert attributes["user.id"] == "1001"
    assert "gen_ai.conversation.id" in attributes


def test_root_span_has_turn_cache_hit_rate(settings, telemetry, spans):
    response = reply("好", input_tokens=100, output_tokens=5)
    response.usage.cached_tokens = 75
    run_chat(settings, telemetry, response)
    attributes = by_name(spans, "chat_turn")[0].attributes
    assert attributes["kurumi.cached_tokens"] == 75
    assert attributes["kurumi.cache_hit_rate"] == 0.75


def test_tool_results_stay_out_of_spans(settings, telemetry, spans):
    secret = "持仓明细-不能进追踪"

    def java(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [{"stockNumber": "600519", "stockName": secret, "quantity": 100,
                                                    "costPrice": 1, "costValue": 100}]})

    model = FakeModel(reply("", ("get_positions", {})), reply("好"))
    with TestClient(create_app(settings, transport=httpx.MockTransport(java), model=model, telemetry=telemetry)) as c:
        c.post("/v1/chat", json={"message": "hi"}, headers=auth())
    dumped = json.dumps([dict(s.attributes) for s in spans.get_finished_spans()], ensure_ascii=False)
    # 模型确实收到了工具结果，但 span 里没有
    assert secret in json.dumps(model.calls[1][0], ensure_ascii=False)
    assert secret not in dumped


def test_tokens_stay_out_of_spans(settings, telemetry, spans):
    token = make_token(1001)
    run_chat(settings, telemetry, reply("", ("get_positions", {})), reply("好"))
    dumped = json.dumps([dict(s.attributes) for s in spans.get_finished_spans()], ensure_ascii=False)
    assert token not in dumped and settings.agent_service_token.get_secret_value() not in dumped


def test_content_can_be_turned_off(settings, spans):
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    from app.metrics import noop_metrics

    off = Telemetry(OtelTracer(provider.get_tracer("t"), capture_content=False), noop_metrics(), lambda: None)
    run_chat(settings, off, reply("", ("get_positions", {"x": "参数"})), reply("回答"), message="问题")
    dumped = json.dumps([dict(s.attributes) for s in spans.get_finished_spans()], ensure_ascii=False)
    assert "问题" not in dumped and "回答" not in dumped and "gen_ai.input.messages" not in dumped
    # 关掉内容之后结构和用量还在
    assert by_name(spans, "execute_tool") and by_name(spans, "chat_turn")[0].attributes["kurumi.stop"] == "answered"


def test_long_content_is_truncated_and_flagged(spans):
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    turn = OtelTracer(provider.get_tracer("t")).turn(user_id=1, conversation_id="c", prompt_ref="p@1",
                                                     input="长" * (MAX_CONTENT_CHARS + 10))
    turn.end()
    attributes = spans.get_finished_spans()[0].attributes
    assert len(attributes["kurumi.input"]) == MAX_CONTENT_CHARS
    assert attributes["kurumi.content.truncated"] is True


def test_error_level_sets_span_status(spans):
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    turn = OtelTracer(provider.get_tracer("t")).turn(user_id=1, conversation_id="c", prompt_ref="p@1", input="x")
    turn.child("model", "generation", model="m").end(level="ERROR", status_message="ModelError")
    turn.end(level="WARNING", status_message="cancelled")
    generation, root = spans.get_finished_spans()
    assert generation.status.status_code is StatusCode.ERROR and generation.status.description == "ModelError"
    assert root.status.status_code is StatusCode.UNSET
    assert root.attributes["kurumi.status_message"] == "cancelled"


def test_tracing_failures_do_not_break_the_turn():
    class Broken:
        def start_span(self, *_, **__):
            raise RuntimeError("boom")

    turn = OtelTracer(Broken()).turn(user_id=1, conversation_id="c", prompt_ref="p@1", input="x")
    turn.child("model", "generation", model="m").end()
    turn.end()


def test_disabled_without_endpoint(settings):
    disabled = create_telemetry(None)
    assert disabled.tracer is None
    disabled.shutdown()


def test_task_worker_spans_keep_trace_id_and_parent(settings, telemetry, spans):
    java = RecordingJava()
    model = FakeModel(reply("", ("get_positions", {})), reply("好"))
    task_settings = settings.model_copy(update={"tasks_enabled": True})
    with TestClient(create_app(task_settings, transport=httpx.MockTransport(GrantJava(java)), model=model,
                               telemetry=telemetry)) as c:
        created = c.post("/v1/tasks", json={"message": "hi"}, headers={**auth(), "traceparent": INCOMING})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if c.get(f"/v1/tasks/{created.json()['taskId']}", headers=auth()).json()["status"] == "completed":
                break
            time.sleep(0.02)
    assert {format(s.context.trace_id, "032x") for s in spans.get_finished_spans()} == {TRACE_ID}
    tool = by_name(spans, "execute_tool")[0]
    assert java.requests[0].headers["traceparent"].split("-")[2] == format(tool.context.span_id, "016x")


# ---- 指标 ----


class TimedModel:
    name = "timed"

    def __init__(self, response=None, error=None):
        self.response, self.error = response, error

    async def stream(self, messages, tools, max_tokens):
        if self.error:
            raise self.error
        yield TextDelta("x")
        yield self.response


async def drain(stream):
    return [event async for event in stream]


@pytest.fixture
def metrics(reader):
    return AgentMetrics(MeterProvider(metric_readers=[reader]).get_meter("test"))


async def test_model_metrics_ttft_and_tpot(metrics, reader):
    response = ModelResponse("答案", [], ModelUsage(100, 11, 80), "stop", first_chunk_s=0.5, last_chunk_s=1.5)
    model = MeteredModel(TimedModel(response), metrics, provider="deepseek")
    await drain(model.stream([], None, 10))

    ttft = points(reader, "gen_ai.client.inference.time_to_first_chunk")
    assert ttft[0].sum == 0.5 and ttft[0].attributes["gen_ai.provider.name"] == "deepseek"
    tpot = points(reader, "kurumi.llm.time_per_output_token")
    assert tpot[0].sum == pytest.approx(0.1)  # (1.5 - 0.5) / (11 - 1)
    assert tpot[0].attributes["gen_ai.output.type"] == "text"
    assert points(reader, "gen_ai.client.inference.usage.input_tokens")[0].value == 100
    assert points(reader, "gen_ai.client.inference.usage.output_tokens")[0].value == 11
    assert points(reader, "gen_ai.client.inference.usage.cache_read.input_tokens")[0].value == 80
    # 命中率单独记一个比例：80 / 100，和绝对值一样按供应商标
    ratio = points(reader, "kurumi.llm.cache_hit_ratio")
    assert ratio[0].sum == pytest.approx(0.8) and ratio[0].count == 1
    assert ratio[0].attributes["gen_ai.provider.name"] == "deepseek"


async def test_cache_hit_ratio_clamped_to_one(metrics, reader):
    # 供应商返回的 cached_tokens 大于 input_tokens 时比例夹到 1，不能越过直方图上界
    response = ModelResponse("答案", [], ModelUsage(100, 11, 120), "stop", first_chunk_s=0.5, last_chunk_s=1.5)
    await drain(MeteredModel(TimedModel(response), metrics, provider="deepseek").stream([], None, 10))
    row = points(reader, "kurumi.llm.cache_hit_ratio")[0]
    assert row.sum == pytest.approx(1.0) and row.count == 1


@pytest.mark.parametrize("output_tokens", [0, 1])
async def test_tpot_skipped_when_too_few_tokens(metrics, reader, output_tokens):
    response = ModelResponse("答", [], ModelUsage(1, output_tokens, 0), "stop", first_chunk_s=0.5, last_chunk_s=0.5)
    await drain(MeteredModel(TimedModel(response), metrics, provider="x").stream([], None, 10))
    assert points(reader, "gen_ai.client.inference.time_to_first_chunk")
    assert not points(reader, "kurumi.llm.time_per_output_token")


async def test_tool_only_response_is_tagged(metrics, reader):
    from app.model import ModelToolCall

    response = ModelResponse("", [ModelToolCall("c", "t", "{}")], ModelUsage(1, 5, 0), "tool_calls",
                             first_chunk_s=0.1, last_chunk_s=0.2)
    await drain(MeteredModel(TimedModel(response), metrics, provider="x").stream([], None, 10))
    assert points(reader, "kurumi.llm.time_per_output_token")[0].attributes["gen_ai.output.type"] == "tool_calls"


async def test_model_error_is_recorded_and_reraised(metrics, reader):
    model = MeteredModel(TimedModel(error=ModelError("boom", transient=True)), metrics, provider="x")
    with pytest.raises(ModelError):
        await drain(model.stream([], None, 10))
    assert points(reader, "gen_ai.client.inference.duration")[0].attributes["error.type"] == "transient"


async def test_cost_uses_configured_prices(metrics, reader):
    from decimal import Decimal

    from app.budget import Prices

    response = ModelResponse("答", [], ModelUsage(1_000_000, 0, 0), "stop")
    model = MeteredModel(TimedModel(response), metrics, provider="x", prices=Prices(Decimal(2), Decimal(1), Decimal(4)))
    await drain(model.stream([], None, 10))
    assert points(reader, "kurumi.llm.cost")[0].value == 2


async def test_model_operation_labels_background_calls(metrics, reader):
    response = ModelResponse("答", [], ModelUsage(1, 1, 0), "stop")
    model = MeteredModel(TimedModel(response), metrics, provider="x")
    with model_operation("memory_extract"):
        await drain(model.stream([], None, 10))
    assert points(reader, "gen_ai.client.inference.duration")[0].attributes["gen_ai.operation.name"] == "memory_extract"


def test_turn_metrics(settings, telemetry, reader):
    response, _ = run_chat(settings, telemetry, reply("", ("get_positions", {})), reply("好"))
    assert response.status_code == 200
    assert points(reader, "kurumi.agent.turn.time_to_first_delta")[0].count == 1
    duration = points(reader, "kurumi.agent.turn.duration")[0]
    assert duration.count == 1 and duration.attributes["kurumi.stop"] == "answered"
    assert points(reader, "kurumi.agent.turn.model_calls")[0].sum == 2
    assert points(reader, "kurumi.agent.turn.tool_calls")[0].sum == 1
    assert points(reader, "kurumi.agent.conversation.turn_index")[0].sum == 1
    assert points(reader, "gen_ai.client.inference.usage.input_tokens")[0].value == 200


def test_metric_labels_have_no_high_cardinality_values(settings, telemetry, reader):
    run_chat(settings, telemetry, reply("", ("get_positions", {})), reply("好"))
    data = reader.get_metrics_data()
    keys = {key for resource in data.resource_metrics for scope in resource.scope_metrics
            for metric in scope.metrics for point in metric.data.data_points for key in point.attributes}
    assert not keys & {"user.id", "user_id", "conversation.id", "gen_ai.conversation.id", "trace_id", "stock_number"}


def test_failed_turn_records_stop_code(settings, telemetry, reader):
    response, _ = run_chat(settings, telemetry, ModelError("boom", transient=False))
    assert "event: error" in response.text
    assert points(reader, "kurumi.agent.turn.duration")[0].attributes["kurumi.stop"] == "model_error"
    assert not points(reader, "kurumi.agent.turn.time_to_first_delta")


def test_turn_index_is_counted_past_the_history_window():
    store = ConversationStore(max_turns=2, drop_step=1)
    assert store.turn_index(1, "c") == 1
    for _ in range(5):
        store.append_turn(1, "c", "问", "答")
    assert store.turn_index(1, "c") == 6
    assert len(store.history(1, "c")) == 4
    assert store.turn_index(2, "c") == 1


async def sse_events(*chunks, gap=0.0):
    for chunk in chunks:
        if gap:
            await asyncio.sleep(gap)
        yield chunk


async def test_sse_metrics_count_events_and_max_gap(metrics, reader):
    stream = instrument_sse(sse_events("event: meta\ndata: {}\n\n", ": ping\n\n", "event: delta\ndata: {}\n\n",
                                       "id: 3\nevent: done\ndata: {}\n\n", gap=0.01), metrics, "chat")
    chunks = await drain(stream)
    assert len(chunks) == 4
    counted = {p.attributes["kurumi.sse.event"]: p.value for p in points(reader, "kurumi.sse.events")}
    # 心跳不算事件
    assert counted == {"meta": 1, "delta": 1, "done": 1}
    assert points(reader, "kurumi.sse.streams")[0].attributes["kurumi.sse.outcome"] == "completed"
    assert points(reader, "kurumi.sse.max_gap")[0].sum >= 0.01


async def test_sse_heartbeat_does_not_hide_a_stall(metrics, reader):
    async def stalled():
        yield "event: meta\ndata: {}\n\n"
        await asyncio.sleep(0.03)
        yield ": ping\n\n"
        await asyncio.sleep(0.03)
        yield "event: done\ndata: {}\n\n"

    await drain(instrument_sse(stalled(), metrics, "tasks"))
    assert points(reader, "kurumi.sse.max_gap")[0].sum >= 0.05


async def test_sse_client_disconnect_is_recorded_and_closes_inner(metrics, reader):
    closed = []

    async def inner():
        try:
            yield "event: meta\ndata: {}\n\n"
            yield "event: delta\ndata: {}\n\n"
        finally:
            closed.append(True)

    stream = instrument_sse(inner(), metrics, "chat")
    await stream.__anext__()
    await stream.aclose()
    assert closed == [True]
    assert points(reader, "kurumi.sse.streams")[0].attributes["kurumi.sse.outcome"] == "client_disconnected"


async def test_sse_unknown_event_label_is_bounded(metrics, reader):
    await drain(instrument_sse(sse_events("event: 用户输入的内容\ndata: {}\n\n"), metrics, "chat"))
    assert points(reader, "kurumi.sse.events")[0].attributes["kurumi.sse.event"] == "other"


def test_chat_route_records_sse_stream(settings, telemetry, reader):
    run_chat(settings, telemetry, reply("好"))
    stream = points(reader, "kurumi.sse.streams")[0]
    assert stream.attributes == {"kurumi.route": "chat", "kurumi.sse.outcome": "completed"}


def test_task_resume_is_counted(settings, telemetry, reader):
    task_settings = settings.model_copy(update={"tasks_enabled": True})
    with TestClient(create_app(task_settings, transport=httpx.MockTransport(GrantJava(RecordingJava())),
                               model=FakeModel(reply("好")), telemetry=telemetry)) as c:
        task_id = c.post("/v1/tasks", json={"message": "hi"}, headers=auth()).json()["taskId"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if c.get(f"/v1/tasks/{task_id}", headers=auth()).json()["status"] == "completed":
                break
            time.sleep(0.02)
        first = c.get(f"/v1/tasks/{task_id}/events", headers=auth())
        resumed = c.get(f"/v1/tasks/{task_id}/events", headers={**auth(), "Last-Event-ID": "1"})
    assert first.status_code == 200 and resumed.status_code == 200
    assert points(reader, "kurumi.sse.resumes")[0].value == 1


# ---- 前端上报 ----


def client_for_timing(settings, telemetry, quota=None):
    return TestClient(create_app(settings, transport=httpx.MockTransport(RecordingJava()), model=FakeModel(),
                                 telemetry=telemetry, quota=quota))


def test_client_timing_is_recorded(settings, telemetry, reader):
    with client_for_timing(settings, telemetry) as c:
        response = c.post("/v1/telemetry/client-timing", json={"firstDeltaMs": 1500}, headers=auth())
    assert response.status_code == 204
    point = points(reader, "kurumi.client.time_to_first_delta")[0]
    assert point.sum == 1.5
    # 用户能控制这个数，所以不带任何标签
    assert dict(point.attributes) == {}


def test_client_timing_requires_login(settings, telemetry, reader):
    with client_for_timing(settings, telemetry) as c:
        response = c.post("/v1/telemetry/client-timing", json={"firstDeltaMs": 1500})
    assert response.status_code == 401
    assert not points(reader, "kurumi.client.time_to_first_delta")


@pytest.mark.parametrize("body", [
    {"firstDeltaMs": -1},
    {"firstDeltaMs": 600_001},
    {"firstDeltaMs": "快"},
    {"firstDeltaMs": "12"},
    {"firstDeltaMs": True},
    {},
    {"firstDeltaMs": 1, "userId": 2},
    {"firstDeltaMs": 1, "metric": "gen_ai.client.inference.usage.input_tokens"},
])
def test_client_timing_rejects_anything_else(settings, telemetry, reader, body):
    with client_for_timing(settings, telemetry) as c:
        response = c.post("/v1/telemetry/client-timing", json=body, headers=auth())
    assert response.status_code == 422
    assert not points(reader, "kurumi.client.time_to_first_delta")


def test_client_timing_rejects_nan(settings, telemetry):
    with client_for_timing(settings, telemetry) as c:
        response = c.post("/v1/telemetry/client-timing", content='{"firstDeltaMs": NaN}',
                          headers={**auth(), "Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.json() == {"code": "invalid_body"}


def test_client_timing_is_rate_limited_separately_from_chat(settings, telemetry):
    from app.quota import QuotaConfig

    with client_for_timing(settings, telemetry, quota=QuotaConfig(requests_per_minute=1)) as c:
        assert c.post("/v1/telemetry/client-timing", json={"firstDeltaMs": 1}, headers=auth()).status_code == 204
        assert c.post("/v1/telemetry/client-timing", json={"firstDeltaMs": 1}, headers=auth()).status_code == 429
        # 上报超限不影响发消息
        assert c.app.state.limiter.acquire(1001) is None


class BrokenInstrument:
    def record(self, *_, **__):
        raise RuntimeError("provider 已关闭")

    add = record


class BrokenMeter:
    def create_histogram(self, *_, **__):
        return BrokenInstrument()

    create_counter = create_histogram


def test_metric_failures_do_not_break_the_turn_or_skip_billing(settings):
    broken = Telemetry(None, AgentMetrics(BrokenMeter()), lambda: None)
    with TestClient(create_app(settings, transport=httpx.MockTransport(RecordingJava()), model=FakeModel(reply("好")),
                               telemetry=broken)) as c:
        response = c.post("/v1/chat", json={"message": "hi"}, headers=auth())
        used = c.get('/v1/quota', headers=auth()).json()['usedTokens']
    assert response.status_code == 200 and "event: done" in response.text
    # 预算记账在记录指标之后，指标出错不能把它跳过
    assert used == 120


async def test_cancelled_model_call_records_duration_once(metrics, reader):
    response = ModelResponse("答", [], ModelUsage(1, 1, 0), "stop")
    stream = MeteredModel(TimedModel(response), metrics, provider="x").stream([], None, 10)
    await stream.__anext__()  # 第一段文字
    await stream.aclose()
    point = points(reader, "gen_ai.client.inference.duration")[0]
    assert point.attributes["error.type"] == "cancelled" and point.count == 1


async def test_closing_after_the_final_response_is_not_a_cancellation(metrics, reader):
    response = ModelResponse("答", [], ModelUsage(1, 1, 0), "stop")
    stream = MeteredModel(TimedModel(response), metrics, provider="x").stream([], None, 10)
    await stream.__anext__()
    await stream.__anext__()  # 最终结果，已经记过
    await stream.aclose()
    recorded = points(reader, "gen_ai.client.inference.duration")
    assert len(recorded) == 1 and "error.type" not in recorded[0].attributes


def test_failed_init_shuts_down_what_was_created(monkeypatch):
    created = []

    class RecordingProvider(TracerProvider):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            created.append(self)
            self.was_shut_down = False

        def shutdown(self):
            self.was_shut_down = True
            super().shutdown()

    def boom(*_, **__):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.otel.TracerProvider", RecordingProvider)
    monkeypatch.setattr("app.otel.MeterProvider", boom)
    result = create_telemetry("http://127.0.0.1:1")
    assert result.tracer is None
    assert created[0].was_shut_down


def test_client_timing_rejects_oversized_body(settings, telemetry, reader):
    with client_for_timing(settings, telemetry) as c:
        response = c.post("/v1/telemetry/client-timing", content=b"x" * 2048,
                          headers={**auth(), "Content-Type": "application/json"})
    assert response.status_code == 413
    assert response.json() == {"code": "body_too_large"}
    assert not points(reader, "kurumi.client.time_to_first_delta")


@pytest.mark.parametrize("value", [0, 12, 12.5, 600_000])
def test_client_timing_accepts_plain_numbers(settings, telemetry, value):
    with client_for_timing(settings, telemetry) as c:
        response = c.post("/v1/telemetry/client-timing", json={"firstDeltaMs": value}, headers=auth())
    assert response.status_code == 204
