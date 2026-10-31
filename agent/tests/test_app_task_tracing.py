"""M3-1 任务级 Langfuse trace 与指标的测试（不依赖数据库/真实模型）。

用记录型 fake tracer 驱动 TaskRegistry：断言每个任务一个 trace、指标字段（排队/执行/取消延迟、token、
费用、工具数、失败原因）正确，且 trace 里不出现 JWT/token。
"""

import asyncio
import json
from decimal import Decimal

import httpx
import pytest

from app.auth import CurrentUser
from app.budget import Prices
from app.kurumi.client import KurumiClient
from app.memory import ConversationStore
from app.model import ModelError, ModelResponse, ModelUsage
from app.prompts import Prompt
from app.runner import TurnRunner
from app.tasks import TaskRegistry
from app.tools.registry import ToolExecutor
from app.tracing import LangfuseTracer, NoopTracer
from tests.conftest import TEST_SERVICE_TOKEN, FakeModel, reply

pytestmark = pytest.mark.anyio
USER = CurrentUser(1001, "eval_alice", False, "alice-jwt")
# 固定单价（元 / 百万 token）：200 输入 + 40 输出、无缓存命中 = 200*2.16 + 40*4.32 = 604.8 → 0.0006048 元
PRICES = Prices(Decimal("2.16"), Decimal("0.216"), Decimal("4.32"))
POSITIONS = {"items": [{"stockNumber": "000001", "stockName": "平安银行", "quantity": 1000, "costPrice": 10.5,
                        "costValue": 10500, "lastPrice": 11.2, "marketValue": 11200, "priceTime": None,
                        "unrealizedPnl": 700, "unrealizedPnlPct": 6.67}]}
QUESTION = "我的平安银行浮盈多少？"


def java(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/positions"):
        return httpx.Response(200, json=POSITIONS)
    return httpx.Response(404, json={"type": "about:blank", "title": "Not Found", "status": 404,
                                     "code": "stock_not_found"})


class RecordingSpan:
    """记录 end 字段的 span；task trace 上的 child 不会被用到，返回自身即可。"""

    def __init__(self, ends: list[dict]):
        self._ends = ends

    def child(self, name, kind, **fields):
        return self

    def end(self, **fields):
        self._ends.append(fields)


class RecordingTracer:
    """实现 Tracer 协议的记录型替身：记录 task() 调用和 task span 的 end 字段。"""

    def __init__(self):
        self.task_calls: list[dict] = []
        self.task_ends: list[dict] = []
        self.turn_calls: list[dict] = []

    def turn(self, *, user_id, conversation_id, prompt_ref, input):
        self.turn_calls.append({"user_id": user_id, "conversation_id": conversation_id,
                                "prompt_ref": prompt_ref, "input": input})
        return RecordingSpan([])

    def task(self, *, user_id, conversation_id, task_id, input):
        self.task_calls.append({"user_id": user_id, "conversation_id": conversation_id,
                                "task_id": task_id, "input": input})
        return RecordingSpan(self.task_ends)


@pytest.fixture
async def http():
    async with httpx.AsyncClient(base_url="http://kurumi.test", transport=httpx.MockTransport(java)) as client:
        yield client


def make_runner(http: httpx.AsyncClient, model) -> TurnRunner:
    return TurnRunner(model=model, tools=ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN)),
                      memory=ConversationStore(), prompt=Prompt("system", 7, "系统提示"),
                      tracer=NoopTracer())


@pytest.fixture
async def registry(http):
    registries: list[TaskRegistry] = []

    def make(model, *, tracer=None, prices=None, **kwargs) -> TaskRegistry:
        options = {"enabled": True, "concurrency": 4, "max_per_user": 2, "retention_s": 3600.0,
                   "event_max": 5000, "sse_max_per_user": 5}
        options.update(kwargs)
        instance = TaskRegistry(make_runner(http, model), tracer=tracer, prices=prices, **options)
        registries.append(instance)
        return instance

    yield make
    for instance in registries:
        await instance.shutdown()


async def wait_for(predicate, *, timeout: float = 3.0, message: str = "等待超时"):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        value = predicate()
        if value:
            return value
        await asyncio.sleep(0.01)
    raise AssertionError(message)


class BlockingModel:
    """记一次调用后一直等（或等事件放行），用来测取消和优雅退出。"""

    name = "blocking-model"

    def __init__(self, text: str = "慢"):
        self.calls = 0
        self.text = text
        self.release = asyncio.Event()

    async def stream(self, messages, tools, max_tokens):
        self.calls += 1
        await self.release.wait()
        yield ModelResponse(self.text, [], ModelUsage(10, 5, 0), "stop")


def end_for(tracer: RecordingTracer, task_id: str) -> dict:
    matches = [end for end in tracer.task_ends if end["metadata"]["taskId"] == task_id]
    assert len(matches) == 1, matches
    return matches[0]


# ---- 完成的任务 ----

async def test_completed_task_records_one_trace_with_metrics(http, registry):
    tracer = RecordingTracer()
    model = FakeModel(reply("", ("get_positions", {})), reply("浮盈 700 元。"))
    tasks = registry(model, tracer=tracer, prices=PRICES)
    task, _ = await tasks.create(USER, QUESTION, None)
    await wait_for(lambda: task.status == "completed")
    # 每个任务一次 task()，带上 taskId/会话/用户消息（不含身份凭证）
    assert len(tracer.task_calls) == 1
    call = tracer.task_calls[0]
    assert call["task_id"] == task.id and call["conversation_id"] == task.conversation_id
    assert call["user_id"] == USER.user_id and call["input"] == QUESTION
    end = end_for(tracer, task.id)
    metadata = end["metadata"]
    assert metadata == {
        "taskId": task.id,
        "status": "completed",
        "stop": "answered",
        "errorCode": None,
        "toolCalls": 1,
        "queueMs": metadata["queueMs"],
        "runMs": metadata["runMs"],
        "cancelLatencyMs": None,
        "inputTokens": 200,
        "outputTokens": 40,
        "cachedTokens": 0,
        "costCny": "0.0006048",
    }
    assert isinstance(metadata["queueMs"], int) and metadata["queueMs"] >= 0
    assert isinstance(metadata["runMs"], int) and metadata["runMs"] >= 0
    assert end["output"] == "浮盈 700 元。"
    # 正常完成的 trace 不标 ERROR/WARNING
    assert "level" not in end and "status_message" not in end


async def test_task_span_output_is_truncated(http, registry):
    tracer = RecordingTracer()
    tasks = registry(FakeModel(reply("长" * 2500)), tracer=tracer, prices=PRICES)
    task, _ = await tasks.create(USER, "写长一点", None)
    await wait_for(lambda: task.status == "completed")
    end = end_for(tracer, task.id)
    assert len(end["output"]) == 2000 and end["output"] == "长" * 2000


# ---- 失败的任务 ----

async def test_failed_task_marks_span_error_with_code(http, registry):
    tracer = RecordingTracer()
    tasks = registry(FakeModel(ModelError("boom")), tracer=tracer, prices=PRICES)
    task, _ = await tasks.create(USER, "问一下", None)
    await wait_for(lambda: task.status == "failed")
    end = end_for(tracer, task.id)
    assert end["level"] == "ERROR" and end["status_message"] == "model_error"
    assert end["metadata"]["status"] == "failed" and end["metadata"]["errorCode"] == "model_error"
    assert end["metadata"]["stop"] is None and end["metadata"]["toolCalls"] == 0
    assert Decimal(end["metadata"]["costCny"]) == 0  # 没有 token 消耗
    assert end["output"] == ""


# ---- 取消 / 中断 ----

async def test_cancelled_task_records_cancel_latency(http, registry):
    tracer = RecordingTracer()
    model = BlockingModel()
    tasks = registry(model, tracer=tracer, prices=PRICES)
    task, _ = await tasks.create(USER, "长任务", None)
    await wait_for(lambda: task.status == "running")
    await tasks.cancel(USER.user_id, task.id)
    await wait_for(lambda: task.status == "cancelled")
    end = end_for(tracer, task.id)
    assert end["level"] == "WARNING" and end["status_message"] == "cancelled"
    assert end["metadata"]["status"] == "cancelled"
    assert end["metadata"]["cancelLatencyMs"] is not None and end["metadata"]["cancelLatencyMs"] >= 0
    assert end["metadata"]["runMs"] >= 0


async def test_queued_task_cancelled_before_start_still_ends_span(http, registry):
    tracer = RecordingTracer()
    model = BlockingModel()
    tasks = registry(model, tracer=tracer, prices=PRICES, concurrency=1)
    first, _ = await tasks.create(USER, "占住并发", "a" * 32)
    await wait_for(lambda: first.status == "running")
    queued, _ = await tasks.create(USER, "排队中", "b" * 32)
    assert queued.status == "queued"
    await tasks.cancel(USER.user_id, queued.id)
    await wait_for(lambda: queued.status == "cancelled")
    # 排队阶段就取消：补建 trace，queueMs 用 created→finished，runMs=0
    end = end_for(tracer, queued.id)
    assert end["metadata"]["status"] == "cancelled" and end["metadata"]["runMs"] == 0
    assert end["metadata"]["queueMs"] >= 0
    assert end["metadata"]["cancelLatencyMs"] is not None


async def test_shutdown_interrupted_task_records_status(http, registry):
    tracer = RecordingTracer()
    model = BlockingModel()
    tasks = registry(model, tracer=tracer, prices=PRICES)
    task, _ = await tasks.create(USER, "长任务", None)
    await wait_for(lambda: task.status == "running")
    await tasks.shutdown()
    end = end_for(tracer, task.id)
    assert task.status == "interrupted"
    assert end["level"] == "WARNING" and end["status_message"] == "interrupted"
    assert end["metadata"]["status"] == "interrupted"
    assert end["metadata"]["cancelLatencyMs"] is None  # shutdown 不是用户取消


# ---- 安全性与默认路径 ----

async def test_trace_fields_never_contain_the_jwt(http, registry):
    token = "SECRET-JWT-TOKEN-0123456789abcdef"
    user = CurrentUser(1001, "eval_alice", False, token)
    tracer = RecordingTracer()
    tasks = registry(FakeModel(reply("答")), tracer=tracer, prices=PRICES)
    task, _ = await tasks.create(user, "问一句", None)
    await wait_for(lambda: task.status == "completed")
    serialized = json.dumps({"taskCalls": tracer.task_calls, "taskEnds": tracer.task_ends,
                             "turnCalls": tracer.turn_calls}, ensure_ascii=False, default=str)
    assert token not in serialized
    assert token not in repr(task) and token not in json.dumps(task.snapshot(), default=str)
    assert tracer.task_calls[0]["input"] == "问一句"


async def test_task_completes_without_tracer_or_prices(http, registry):
    tasks = registry(FakeModel(reply("答")))  # tracer=None, prices=None
    task, _ = await tasks.create(USER, "问一句", None)
    await wait_for(lambda: task.status == "completed")
    assert task.answer == "答" and task._span is None


async def test_costs_are_omitted_without_prices(http, registry):
    tracer = RecordingTracer()
    tasks = registry(FakeModel(reply("答")), tracer=tracer)  # 有 tracer、没 prices
    task, _ = await tasks.create(USER, "问一句", None)
    await wait_for(lambda: task.status == "completed")
    assert end_for(tracer, task.id)["metadata"]["costCny"] is None


# ---- tracing.py 的 task() 本身 ----

class FakeObservation:
    def __init__(self, log, **fields):
        self.log, self.fields = log, fields
        log.append(fields)

    def start_observation(self, **fields):
        return FakeObservation(self.log, **fields)

    def update(self, **fields):
        self.fields.update(fields)

    def end(self):
        self.fields["ended"] = True


class FakeLangfuse:
    def __init__(self):
        self.log = []

    def start_observation(self, **fields):
        return FakeObservation(self.log, **fields)


def test_langfuse_task_observation_shape():
    client = FakeLangfuse()
    span = LangfuseTracer(client).task(user_id=1001, conversation_id="c" * 32, task_id="t" * 32, input="问题")
    obs = client.log[0]
    # 创建时只有 taskId（不放 prompt/JWT）
    assert obs["name"] == "agent_task" and obs["as_type"] == "agent" and obs["input"] == "问题"
    assert obs["metadata"] == {"taskId": "t" * 32}
    span.end(metadata={"taskId": "t" * 32, "status": "completed"}, output="答")
    assert obs["metadata"]["status"] == "completed" and obs["ended"] is True
    assert obs["output"] == "答"


def test_task_tracing_failure_falls_back_to_noop():
    class Broken:
        def start_observation(self, **_):
            raise RuntimeError("langfuse down")

    span = LangfuseTracer(Broken()).task(user_id=1, conversation_id="c", task_id="t", input="hi")
    span.end(metadata={"taskId": "t"})  # 降级成 no-op，不抛异常


async def test_broken_task_tracer_does_not_break_the_task(http, registry):
    class ExplodingTracer(RecordingTracer):
        def task(self, **_):
            raise RuntimeError("tracing down")

    tracer = ExplodingTracer()
    tasks = registry(FakeModel(reply("答")), tracer=tracer, prices=PRICES)
    task, _ = await tasks.create(USER, "问一句", None)
    await wait_for(lambda: task.status == "completed")
    assert task.answer == "答" and task._span is None
    assert tracer.task_ends == []


def test_noop_tracer_task_is_safe():
    span = NoopTracer().task(user_id=1, conversation_id="c", task_id="t", input="hi")
    span.child("x", "tool").end()
    span.end(metadata={"taskId": "t"})


def test_task_trace_records_native_user_and_session_fields():
    from langfuse import Langfuse
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    client = Langfuse(public_key="pk-test-task-trace", secret_key="sk-test", tracer_provider=TracerProvider(),
                      span_exporter=exporter)
    try:
        tracer = LangfuseTracer(client)
        conversation_id = "d" * 32
        span = tracer.task(user_id=1001, conversation_id=conversation_id, task_id="t" * 32, input="问题")
        span.end(metadata={"taskId": "t" * 32, "status": "completed"})
        client.flush()
        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        attrs = spans[0].attributes
        assert attrs["user.id"] == "1001" and attrs["session.id"] == conversation_id
        assert "t" * 32 in attrs["langfuse.observation.metadata.taskId"]
    finally:
        client.shutdown()
