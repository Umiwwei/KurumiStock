"""M2-B1 进程内任务注册表（app/tasks.py）的测试：状态机、事件 seq、取消、JWT 过期、幂等、并发、优雅退出。"""

import asyncio
import json
import time

import httpx
import pytest

from app.auth import CurrentUser, verify_token
from app.config import Settings
from app.graph.turn import TurnLimits
from app.kurumi.client import KurumiClient
from app.main import create_app
from app.memory import ConversationStore
from app.model import ModelResponse, ModelUsage
from app.prompts import Prompt
from app.runner import TurnRunner
from app.tasks import TaskNotCancellable, TaskNotFound, TaskRegistry, TaskRejected
from app.tools.registry import ToolExecutor
from app.tracing import NoopTracer
from tests.conftest import TEST_JWT_SECRET, TEST_SERVICE_TOKEN, FakeModel, make_token, reply

pytestmark = pytest.mark.anyio
USER = CurrentUser(1001, "eval_alice", False, "alice-jwt")
OTHER = CurrentUser(1002, "eval_bob", False, "bob-jwt")
POSITIONS = {"items": [{"stockNumber": "000001", "stockName": "平安银行", "quantity": 1000, "costPrice": 10.5,
                        "costValue": 10500, "lastPrice": 11.2, "marketValue": 11200, "priceTime": None,
                        "unrealizedPnl": 700, "unrealizedPnlPct": 6.67}]}


def java(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/positions"):
        return httpx.Response(200, json=POSITIONS)
    return httpx.Response(404, json={"type": "about:blank", "title": "Not Found", "status": 404,
                                     "code": "stock_not_found"})


@pytest.fixture
async def http():
    async with httpx.AsyncClient(base_url="http://kurumi.test", transport=httpx.MockTransport(java)) as client:
        yield client


def make_runner(http: httpx.AsyncClient, model, *, limits: TurnLimits | None = None) -> TurnRunner:
    return TurnRunner(model=model, tools=ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN)),
                      memory=ConversationStore(), prompt=Prompt("system", 7, "系统提示"),
                      tracer=NoopTracer(), limits=limits or TurnLimits())


@pytest.fixture
async def registry(http):
    """注册表工厂：每个测试自己决定模型和参数，测试结束统一 shutdown，避免留下没结束的 worker。"""
    registries: list[TaskRegistry] = []

    def make(model, *, limits: TurnLimits | None = None, **kwargs) -> TaskRegistry:
        options = {"enabled": True, "concurrency": 4, "max_per_user": 2, "retention_s": 3600.0,
                   "event_max": 5000, "sse_max_per_user": 5}
        options.update(kwargs)
        instance = TaskRegistry(make_runner(http, model, limits=limits), **options)
        registries.append(instance)
        return instance

    yield make
    for instance in registries:
        await instance.shutdown()


async def wait_for(predicate, *, timeout: float = 2.0, message: str = "等待超时"):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        value = predicate()
        if value:
            return value
        await asyncio.sleep(0.01)
    raise AssertionError(message)


class BlockingModel:
    """立刻记一次调用，然后等测试放行；用来观察 running/queued 和取消。"""

    name = "blocking-model"

    def __init__(self, text: str = "慢"):
        self.calls = 0
        self.text = text
        self.release = asyncio.Event()

    async def stream(self, messages, tools, max_tokens):
        self.calls += 1
        await self.release.wait()
        yield ModelResponse(self.text, [], ModelUsage(10, 5, 0), "stop")


class DelayedFakeModel:
    """延迟一段时间再交给 FakeModel 回复，用来把模型调用卡到 JWT 过期之后。"""

    name = "delayed-fake-model"

    def __init__(self, delay: float, *script):
        self.delay = delay
        self.inner = FakeModel(*script)

    @property
    def calls(self):
        return self.inner.calls

    async def stream(self, messages, tools, max_tokens):
        await asyncio.sleep(self.delay)
        async for event in self.inner.stream(messages, tools, max_tokens):
            yield event


# ---- 1. 正常生命周期与事件 ----

async def test_create_runs_to_completion_with_ordered_events(http, registry):
    model = FakeModel(reply("", ("get_positions", {})), reply("浮盈 700 元。"))
    tasks = registry(model)
    task, created = await tasks.create(USER, "我的平安银行浮盈多少？", None)
    # create 返回时 worker 还没跑到，状态是 queued
    assert created is True and task.status == "queued"
    assert len(task.conversation_id) == 32 and task.last_event_seq == 0 and task.answer == ""
    await wait_for(lambda: task.status == "completed")
    assert (task.answer, task.stop) == ("浮盈 700 元。", "answered")
    assert task.usage == {"inputTokens": 200, "outputTokens": 40, "cachedTokens": 0}
    assert task.tool_calls == [{"name": "get_positions", "args": {}, "ok": True, "error": None}]
    assert task.started_at is not None and task.finished_at is not None
    assert task.finished_at >= task.started_at and task._user is None
    # seq 从 1 严格递增、无重复无空洞；progress 在 running 开始和每次工具结果后各一条
    seqs = [event["seq"] for event in task.events]
    assert seqs == list(range(1, len(seqs) + 1)) and task.last_event_seq == len(task.events)
    kinds = [event["type"] for event in task.events]
    assert kinds[0] == "progress" and kinds[-1] == "done"
    assert {"meta", "tool_call", "tool_result", "delta"} <= set(kinds)
    assert [event["step"] for event in task.events if event["type"] == "progress"] == [0, 1]

    snapshot = task.snapshot()
    assert snapshot["taskId"] == task.id and snapshot["status"] == "completed"
    assert snapshot["answer"] == "浮盈 700 元。" and snapshot["errorCode"] is None
    assert snapshot["lastEventSeq"] == task.last_event_seq
    assert {"taskId", "conversationId", "status", "answer", "stop", "errorCode", "usage", "toolCalls",
            "lastEventSeq", "createdAt", "startedAt", "finishedAt"} <= set(snapshot)
    assert task.summary() == {"taskId": task.id, "conversationId": task.conversation_id, "status": "completed",
                              "createdAt": task.created_at, "startedAt": task.started_at,
                              "finishedAt": task.finished_at, "lastEventSeq": task.last_event_seq}
    # 身份/JWT 不出现在任何对外数据或 repr 里
    assert USER.token not in json.dumps(snapshot) and USER.token not in repr(task)
    # replay 的边界：从头回放等于全部事件，after=lastEventSeq 为空
    assert tasks.replay(task, 0) == task.events
    assert tasks.replay(task, task.last_event_seq) == []


# ---- 2. 会话/用户并发限制 ----

async def test_conversation_busy_user_limit_and_parallel_conversations(http, registry):
    model = BlockingModel()
    tasks = registry(model)  # concurrency=4, max_per_user=2
    first, _ = await tasks.create(USER, "第一", "a" * 32)
    await wait_for(lambda: first.status == "running")
    with pytest.raises(TaskRejected) as busy:
        await tasks.create(USER, "同一会话的第二个", "a" * 32)
    assert busy.value.code == "conversation_busy"
    # 不同会话可以同时 running
    second, _ = await tasks.create(USER, "另一个会话", "b" * 32)
    await wait_for(lambda: second.status == "running")
    with pytest.raises(TaskRejected) as limited:
        await tasks.create(USER, "第三个会话", "c" * 32)
    assert limited.value.code == "task_limit_exceeded"
    # 会话按 (userId, conversationId) 隔离：另一个用户用同一个会话 ID 不受影响
    other, _ = await tasks.create(OTHER, "别人的任务", "a" * 32)
    assert other.id != first.id
    model.release.set()
    await wait_for(lambda: all(task.status == "completed" for task in (first, second, other)))


# ---- 3. 幂等键 ----

async def test_idempotency_key_replays_and_conflicts(http, registry):
    model = FakeModel(*[reply("答") for _ in range(6)])
    tasks = registry(model)
    first, created = await tasks.create(USER, "问题", None, idempotency_key="key-1")
    assert created is True
    again, created = await tasks.create(USER, "问题", None, idempotency_key="key-1")
    assert created is False and again is first
    with pytest.raises(TaskRejected) as conflict:
        await tasks.create(USER, "不同的问题", None, idempotency_key="key-1")
    assert conflict.value.code == "idempotency_conflict"
    # 不同用户同 key 完全隔离
    other, created = await tasks.create(OTHER, "问题", None, idempotency_key="key-1")
    assert created is True and other.id != first.id
    # 终态后重放仍返回原任务，不会重新执行
    await wait_for(lambda: first.status == "completed" and other.status == "completed")
    replay, created = await tasks.create(USER, "问题", None, idempotency_key="key-1")
    assert created is False and replay.id == first.id


async def test_idempotency_entries_expire(http, registry):
    now = {"t": 100.0}
    tasks = registry(FakeModel(reply("答"), reply("答")), clock=lambda: now["t"])
    first, created = await tasks.create(USER, "问题", None, idempotency_key="k")
    assert created is True
    now["t"] += 24 * 3600 + 1
    second, created = await tasks.create(USER, "问题", None, idempotency_key="k")
    assert created is True and second.id != first.id


# ---- 4. 取消 ----

async def test_cancel_stops_a_running_task_within_two_seconds(http, registry):
    model = BlockingModel()
    tasks = registry(model)
    task, _ = await tasks.create(USER, "长任务", None)
    await wait_for(lambda: task.status == "running" and model.calls == 1)
    started = time.monotonic()
    await tasks.cancel(USER.user_id, task.id)
    await wait_for(lambda: task.status == "cancelled", timeout=2.0)
    assert time.monotonic() - started < 2.0
    assert (task.cancel_requested, task._user) == (True, None)
    assert task.events[-1] == {"seq": task.last_event_seq, "type": "error", "code": "cancelled"}
    # 取消后不再发起新的模型调用
    assert model.calls == 1
    await asyncio.sleep(0.1)
    assert model.calls == 1
    # 重复取消幂等
    assert await tasks.cancel(USER.user_id, task.id) is task


async def test_cancel_after_completion_is_rejected(http, registry):
    tasks = registry(FakeModel(reply("答")))
    task, _ = await tasks.create(USER, "问题", None)
    await wait_for(lambda: task.status == "completed")
    with pytest.raises(TaskNotCancellable):
        await tasks.cancel(USER.user_id, task.id)


async def test_cancel_while_queued_never_calls_the_model(http, registry):
    model = BlockingModel()
    tasks = registry(model, concurrency=1)
    first, _ = await tasks.create(USER, "一", "1" * 32)
    await wait_for(lambda: first.status == "running")
    queued, _ = await tasks.create(USER, "二", "2" * 32)
    assert queued.status == "queued"
    await tasks.cancel(USER.user_id, queued.id)
    await wait_for(lambda: queued.status == "cancelled")
    assert model.calls == 1  # 排队中的任务取消后从未调用模型
    assert queued._user is None
    model.release.set()
    await wait_for(lambda: first.status == "completed")


# ---- 5. JWT 过期 ----

async def test_expired_jwt_fails_the_task_and_stops_calling_the_model(http, registry):
    user = CurrentUser(1001, "eval_alice", False, "alice-jwt", expires_at=time.time() + 0.5)
    model = DelayedFakeModel(0.8, reply("", ("get_positions", {})), reply("不应答"))
    tasks = registry(model)
    task, _ = await tasks.create(user, "长任务", None)
    await wait_for(lambda: task.status in ("failed", "completed"), timeout=3.0)
    # 第一次模型调用还没过期，返回工具调用后到工具边界时 JWT 已过期：不再发起第二次模型调用
    assert task.status == "failed" and task.error_code == "auth_expired"
    assert len(model.calls) == 1
    assert task.events[-1] == {"seq": task.last_event_seq, "type": "error", "code": "auth_expired"}
    assert task._user is None


# ---- 6. 优雅退出 ----

async def test_shutdown_marks_running_tasks_interrupted_and_notifies_subscribers(http, registry):
    model = BlockingModel()
    tasks = registry(model)
    task, _ = await tasks.create(USER, "长任务", None)
    await wait_for(lambda: task.status == "running")
    queue = tasks.subscribe(task)
    await tasks.shutdown()
    assert task.status == "interrupted" and task.error_code is None and task._user is None
    assert task.events[-1] == {"seq": task.last_event_seq, "type": "error", "code": "interrupted"}
    received = []
    while True:
        item = await asyncio.wait_for(queue.get(), timeout=1.0)
        if item is None:
            break
        received.append(item)
    assert [event["code"] for event in received if event["type"] == "error"] == ["interrupted"]
    # 已终态的任务订阅时立刻拿到结束哨兵
    late = tasks.subscribe(task)
    assert late.get_nowait() is None
    tasks.unsubscribe(task, late)
    tasks.unsubscribe(task, queue)


# ---- 7. 并发上限与排队 ----

async def test_concurrency_one_keeps_the_second_task_queued(http, registry):
    model = BlockingModel()
    tasks = registry(model, concurrency=1)
    first, _ = await tasks.create(USER, "一", "1" * 32)
    await wait_for(lambda: first.status == "running")
    second, _ = await tasks.create(USER, "二", "2" * 32)
    assert second.status == "queued" and second.started_at is None
    model.release.set()
    await wait_for(lambda: second.status == "completed")
    assert first.status == "completed"
    # 第二个任务在第一个结束之后才开始执行
    assert second.started_at is not None and second.started_at >= first.finished_at


# ---- 8. 跨用户 ----

async def test_tasks_are_isolated_between_users(http, registry):
    tasks = registry(FakeModel(reply("答")))
    task, _ = await tasks.create(USER, "问题", None)
    await wait_for(lambda: task.status == "completed")
    assert tasks.get(OTHER.user_id, task.id) is None
    with pytest.raises(TaskNotFound):
        await tasks.cancel(OTHER.user_id, task.id)
    with pytest.raises(TaskNotFound):
        await tasks.cancel(USER.user_id, "0" * 32)


# ---- 9. 保留期清理 ----

async def test_terminal_tasks_are_purged_after_retention(http, registry):
    now = {"t": 1000.0}
    tasks = registry(FakeModel(reply("答")), retention_s=60.0,
                     clock=lambda: now["t"], wall_clock=lambda: 1_700_000_000.0)
    task, _ = await tasks.create(USER, "问题", None)
    await wait_for(lambda: task.status == "completed")
    assert tasks.get(USER.user_id, task.id) is task
    now["t"] += 61.0
    assert tasks.get(USER.user_id, task.id) is None
    page, cursor = tasks.list(USER.user_id)
    assert page == [] and cursor is None


async def test_task_capacity_evicts_the_oldest_terminal_task(http, registry, monkeypatch):
    import app.tasks as tasks_module

    monkeypatch.setattr(tasks_module, "MAX_TASKS", 2)
    model = FakeModel(*[reply("答") for _ in range(4)])
    tasks = registry(model)
    created = []
    for index in range(3):
        task, _ = await tasks.create(USER, f"问题{index}", f"{index}" * 32)
        await wait_for(lambda t=task: t.status == "completed")
        created.append(task)
    assert tasks.get(USER.user_id, created[0].id) is None
    assert tasks.get(USER.user_id, created[1].id) is created[1]
    assert tasks.get(USER.user_id, created[2].id) is created[2]


# ---- 10. 事件上限 ----

async def test_event_limit_drops_oldest_but_keeps_seq_and_last_event_seq(http, registry):
    model = FakeModel(reply("", *([("get_positions", {})] * 12)), reply("够了"))
    tasks = registry(model, event_max=10, limits=TurnLimits(max_tool_calls=20))
    task, _ = await tasks.create(USER, "问题", None)
    await wait_for(lambda: task.status == "completed")
    assert task.last_event_seq > 10 and len(task.events) == 10
    seqs = [event["seq"] for event in task.events]
    assert len(set(seqs)) == 10 and seqs == sorted(seqs)
    assert task.events[-1]["seq"] == task.last_event_seq and seqs[0] > 1
    # after 小于最老可用 seq：从最老可用的开始，不报错、不回退
    assert tasks.replay(task, 0) == task.events
    assert tasks.replay(task, seqs[0] - 1) == task.events
    assert tasks.replay(task, task.last_event_seq) == []


# ---- 开关、SSE 连接数与配置 ----

async def test_disabled_registry_rejects_create(http, registry):
    tasks = registry(FakeModel(reply("答")), enabled=False)
    assert tasks.enabled is False
    with pytest.raises(TaskRejected) as rejected:
        await tasks.create(USER, "问题", None)
    assert rejected.value.code == "tasks_disabled"


async def test_stream_connections_are_limited_per_user(http, registry):
    tasks = registry(FakeModel(), sse_max_per_user=2)
    tasks.open_stream(USER.user_id)
    tasks.open_stream(USER.user_id)
    with pytest.raises(TaskRejected) as rejected:
        tasks.open_stream(USER.user_id)
    assert rejected.value.code == "too_many_streams"
    # 另一个用户单独计数；关闭一个后可以再打开
    tasks.open_stream(OTHER.user_id)
    tasks.close_stream(USER.user_id)
    tasks.open_stream(USER.user_id)
    tasks.close_stream(USER.user_id)
    tasks.close_stream(USER.user_id)
    tasks.close_stream(USER.user_id)  # 多关一次不影响


def test_verify_token_records_expiry(settings):
    user = verify_token(make_token(expires_in=120), settings)
    assert user.expires_at is not None and abs(user.expires_at - (time.time() + 120)) < 5


def test_task_settings_defaults():
    default = Settings(AGENT_SERVICE_TOKEN=TEST_SERVICE_TOKEN, JWT_SECRET=TEST_JWT_SECRET)
    assert (default.tasks_enabled, default.task_concurrency, default.task_max_per_user,
            default.task_retention_s, default.task_event_max, default.heartbeat_s,
            default.task_sse_max_per_user) == (False, 4, 2, 3600.0, 5000, 15.0, 5)


def test_main_wires_task_registry_from_settings(tmp_path):
    from fastapi.testclient import TestClient

    settings = Settings(AGENT_SERVICE_TOKEN=TEST_SERVICE_TOKEN, JWT_SECRET=TEST_JWT_SECRET,
                        KURUMI_API_URL="http://kurumi.test", AGENT_STATE_DIR=str(tmp_path / "state"),
                        AGENT_TASKS_ENABLED="true", AGENT_TASK_SSE_MAX_PER_USER="2")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"items": []}))
    app = create_app(settings, transport=transport, model=FakeModel())
    with TestClient(app):
        tasks = app.state.tasks
        assert isinstance(tasks, TaskRegistry) and tasks.enabled is True
        # 每个用户 2 个 SSE 连接的上限来自 settings
        tasks.open_stream(1)
        tasks.open_stream(1)
        with pytest.raises(TaskRejected):
            tasks.open_stream(1)


async def test_internal_worker_failure_still_emits_a_terminal_error_event():
    """worker 异常路径也必须补终态 error 事件，否则 SSE 客户端只拿到 None 哨兵、误以为断线。"""

    class BrokenRunner:
        limits = TurnLimits()

        async def run(self, *args, **kwargs):
            raise RuntimeError("boom")
            yield  # pragma: no cover — 让它成为异步生成器

    tasks = TaskRegistry(BrokenRunner(), enabled=True)
    try:
        task, _ = await tasks.create(USER, "hi", None)
        await wait_for(lambda: task.status in ("failed",), message="任务没有进入终态")
        assert task.status == "failed" and task.error_code == "internal"
        assert task.events[-1]["type"] == "error" and task.events[-1]["code"] == "internal"
        assert [event["seq"] for event in task.events] == list(range(1, len(task.events) + 1))
    finally:
        await tasks.shutdown()
