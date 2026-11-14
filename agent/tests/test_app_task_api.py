"""M2 任务 HTTP/SSE 接口（app/task_api.py）的测试：真实 FastAPI 应用 + FakeModel，不依赖数据库/真实模型。

用 Starlette TestClient 的流式接口驱动 SSE（TestClient 支持边收边读和提前断开），需要慢模型的场景
在本文件内写带 asyncio.sleep 的模型包装（不改 conftest）。
"""

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import prompts
from app.config import Settings
from app.main import create_app
from app.model import ModelResponse, ModelUsage, TextDelta
from tests.conftest import TEST_JWT_SECRET, TEST_SERVICE_TOKEN, FakeModel, GrantJava, make_token, reply

USER_ID = 1001
OTHER_ID = 1002
POSITIONS = {"items": [{"stockNumber": "000001", "stockName": "平安银行", "quantity": 1000, "costPrice": 10.5,
                        "costValue": 10500, "lastPrice": 11.2, "marketValue": 11200, "priceTime": None,
                        "unrealizedPnl": 700, "unrealizedPnlPct": 6.67}]}


def java(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/positions"):
        return httpx.Response(200, json=POSITIONS)
    return httpx.Response(404, json={"type": "about:blank", "title": "Not Found", "status": 404,
                                     "code": "stock_not_found"})


def auth(user_id: int = USER_ID, **kwargs) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(user_id, **kwargs)}"}


def test_compat_chat_uses_the_task_state_machine(app_factory):
    with TestClient(app_factory(FakeModel(reply("回答")))) as client:
        response = client.post("/v1/chat", json={"message": "问题"}, headers=auth())
        assert response.status_code == 200
        tasks, _ = client.app.state.tasks.list(USER_ID)
        assert len(tasks) == 1 and tasks[0].status == "completed" and tasks[0].answer == "回答"


def test_active_task_also_blocks_compat_chat(app_factory):
    with TestClient(app_factory(SlowDeltaModel(["回答"], delay=0.5))) as client:
        conversation = "a" * 32
        first = client.post("/v1/tasks", json={"message": "长任务", "conversationId": conversation}, headers=auth())
        assert first.status_code == 202
        second = client.post("/v1/chat", json={"message": "另一个问题", "conversationId": conversation}, headers=auth())
        assert second.status_code == 409 and second.json()["code"] == "conversation_busy"


@pytest.fixture
def app_factory(tmp_path):
    def make(model, *, quota=None, monthly_budget=None, **settings_overrides):
        values = {"AGENT_SERVICE_TOKEN": TEST_SERVICE_TOKEN, "JWT_SECRET": TEST_JWT_SECRET,
                  "KURUMI_API_URL": "http://kurumi.test", "AGENT_STATE_DIR": str(tmp_path / "state"),
                  "AGENT_TASKS_ENABLED": "true"}
        values.update(settings_overrides)
        return create_app(Settings(**values), transport=httpx.MockTransport(make.grants), model=model,
                          quota=quota, monthly_budget=monthly_budget)

    make.grants = GrantJava(java)
    return make


class SlowDeltaModel:
    """每个 delta 之间 sleep 的模型：任务会持续一段时间，用来测断线、重连、取消和心跳。"""

    name = "slow-delta-model"

    def __init__(self, chunks, delay: float):
        self.chunks = list(chunks)
        self.delay = delay
        self.calls = 0

    async def stream(self, messages, tools, max_tokens):
        import asyncio

        self.calls += 1
        for chunk in self.chunks:
            await asyncio.sleep(self.delay)
            yield TextDelta(chunk)
        yield ModelResponse("".join(self.chunks), [], ModelUsage(10, 5, 0), "stop")


class DelayedModel:
    """先 sleep 再交给 FakeModel 回复：用来把第一次模型调用卡到 JWT 过期之后。"""

    name = "delayed-model"

    def __init__(self, delay: float, *script):
        self.delay = delay
        self.inner = FakeModel(*script)

    @property
    def calls(self):
        return self.inner.calls

    async def stream(self, messages, tools, max_tokens):
        import asyncio

        await asyncio.sleep(self.delay)
        async for event in self.inner.stream(messages, tools, max_tokens):
            yield event


def iter_sse(lines):
    """把 SSE 行流转成 {"event", "id", "data"} 或 {"comment": 行}。"""
    event, event_id, data = None, None, []
    for line in lines:
        if line.startswith(":"):
            yield {"comment": line}
            continue
        if line == "":
            if event is not None:
                yield {"event": event, "id": event_id, "data": json.loads("\n".join(data))}
            event, event_id, data = None, None, []
            continue
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "event":
            event = value
        elif field == "id":
            event_id = int(value)
        elif field == "data":
            data.append(value)
    assert event is None, "SSE 流在事件中途结束"


class SSEReader:
    """按事件读取 SSE，且保持底层行迭代器/响应流存活（临时 next(iter_lines()) 被 GC 会关掉流）。"""

    def __init__(self, lines):
        self._items = iter_sse(lines)

    def next_event(self):
        while True:
            item = next(self._items)
            if "comment" not in item:
                return item

    def events_until(self, predicate):
        collected = []
        while True:
            item = next(self._items)
            if "comment" in item:
                continue
            collected.append(item)
            if predicate(item):
                return collected


def collect_sse(client, path, *, headers=None, params=None):
    """读完一条 SSE 流（只用于会自己结束的流：任务已终态，或读到最后会到终态）。"""
    with client.stream("GET", path, headers=headers, params=params) as response:
        assert response.status_code == 200, response.read()
        return [item for item in iter_sse(response.iter_lines()) if "comment" not in item]


def wait_status(client, task_id, statuses, *, headers=None, timeout=5.0):
    probe = headers or auth()
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        response = client.get(f"/v1/tasks/{task_id}", headers=probe)
        assert response.status_code == 200, response.text
        last = response.json()
        if last["status"] in statuses:
            return last
        time.sleep(0.02)
    raise AssertionError(f"等待任务状态超时：{last}")


def create_task(client, message="你好", *, headers=None, **extra):
    return client.post("/v1/tasks", json={"message": message, **extra}, headers=headers or auth())


# ---- 1. 鉴权、开关、参数校验 ----

def test_task_endpoints_require_jwt(app_factory):
    app = app_factory(FakeModel(reply("答")))
    task_id = "0" * 32
    with TestClient(app) as client:
        requests = [
            client.post("/v1/tasks", json={"message": "hi"}),
            client.get(f"/v1/tasks/{task_id}"),
            client.get("/v1/tasks"),
            client.get(f"/v1/tasks/{task_id}/events"),
            client.delete(f"/v1/tasks/{task_id}"),
        ]
    for response in requests:
        assert response.status_code == 401 and response.json() == {"code": "unauthenticated"}


def test_all_task_endpoints_are_404_when_disabled(app_factory):
    app = app_factory(FakeModel(reply("答")), AGENT_TASKS_ENABLED="false")
    task_id = "0" * 32
    with TestClient(app) as client:
        requests = [
            client.post("/v1/tasks", json={"message": "hi"}, headers=auth()),
            client.get(f"/v1/tasks/{task_id}", headers=auth()),
            client.get("/v1/tasks", headers=auth()),
            client.get(f"/v1/tasks/{task_id}/events", headers=auth()),
            client.delete(f"/v1/tasks/{task_id}", headers=auth()),
        ]
    for response in requests:
        assert response.status_code == 404 and response.json() == {"code": "tasks_disabled"}


def test_create_validates_body_and_idempotency_key(app_factory):
    app = app_factory(FakeModel(*[reply("答")] * 5))
    with TestClient(app) as client:
        for body in ({"message": "   "}, {"message": "x" * 2001}, {"message": "hi", "userId": 1002},
                     {"message": "hi", "conversationId": "../x"}):
            assert client.post("/v1/tasks", json=body, headers=auth()).status_code == 422, body
        too_long = client.post("/v1/tasks", json={"message": "hi"},
                               headers={**auth(), "Idempotency-Key": "k" * 129})
        assert too_long.status_code == 400 and too_long.json() == {"code": "invalid_idempotency_key"}
        # 空白键当作没传
        assert create_task(client, headers={**auth(), "Idempotency-Key": "   "}).status_code == 202


# ---- 2. 正常生命周期 ----

def test_create_runs_to_completion_and_snapshot_is_complete(app_factory):
    model = FakeModel(reply("", ("get_positions", {})), reply("浮盈 700 元。"))
    app = app_factory(model)
    with TestClient(app) as client:
        created = create_task(client, "我的平安银行浮盈多少？")
        assert created.status_code == 202
        body = created.json()
        assert set(body) == {"taskId", "conversationId", "status"}
        assert len(body["taskId"]) == 32 and len(body["conversationId"]) == 32
        assert body["status"] in {"queued", "running"}
        snapshot = wait_status(client, body["taskId"], {"completed"})
    assert snapshot["taskId"] == body["taskId"] and snapshot["status"] == "completed"
    assert snapshot["conversationId"] == body["conversationId"]
    assert (snapshot["answer"], snapshot["stop"]) == ("浮盈 700 元。", "answered")
    assert snapshot["usage"] == {"inputTokens": 200, "outputTokens": 40, "cachedTokens": 0}
    assert snapshot["toolCalls"] == [{"name": "get_positions", "args": {}, "ok": True, "error": None}]
    assert snapshot["lastEventSeq"] > 0 and snapshot["errorCode"] is None
    assert snapshot["cancelRequested"] is False
    assert isinstance(snapshot["createdAt"], float) and snapshot["finishedAt"] >= snapshot["startedAt"]


# ---- 3. 跨用户隔离 ----

def test_tasks_are_invisible_to_other_users(app_factory):
    app = app_factory(FakeModel(reply("答")))
    with TestClient(app) as client:
        task_id = create_task(client).json()["taskId"]
        wait_status(client, task_id, {"completed"})
        other = auth(OTHER_ID)
        responses = [
            client.get(f"/v1/tasks/{task_id}", headers=other),
            client.get(f"/v1/tasks/{task_id}/events", headers=other),
            client.delete(f"/v1/tasks/{task_id}", headers=other),
        ]
    for response in responses:
        assert response.status_code == 404 and response.json() == {"code": "task_not_found"}


# ---- 4. 会话/用户并发限制 ----

def test_conversation_busy_and_user_limit(app_factory):
    model = SlowDeltaModel(["一", "二", "三"], delay=0.3)
    app = app_factory(model, AGENT_TASK_MAX_PER_USER="2")
    with TestClient(app) as client:
        first = create_task(client, "一", conversationId="a" * 32)
        assert first.status_code == 202 and first.json()["status"] in {"queued", "running"}
        wait_status(client, first.json()["taskId"], {"running"})
        busy = create_task(client, "二", conversationId="a" * 32)
        assert busy.status_code == 409 and busy.json() == {"code": "conversation_busy"}
        second = create_task(client, "三", conversationId="b" * 32)
        assert second.status_code == 202
        limited = create_task(client, "四", conversationId="c" * 32)
        assert limited.status_code == 429 and limited.json() == {"code": "task_limit_exceeded"}
        assert limited.headers["Retry-After"] == "60"


# ---- 5. 幂等键 ----

def test_idempotency_key_semantics(app_factory):
    app = app_factory(FakeModel(*[reply("答")] * 8))
    headers = {**auth(), "Idempotency-Key": "key-1"}
    with TestClient(app) as client:
        first = client.post("/v1/tasks", json={"message": "问题"}, headers=headers)
        second = client.post("/v1/tasks", json={"message": "问题"}, headers=headers)
        assert first.status_code == second.status_code == 202
        assert first.json()["taskId"] == second.json()["taskId"]
        conflict = client.post("/v1/tasks", json={"message": "别的问题"}, headers=headers)
        assert conflict.status_code == 409 and conflict.json() == {"code": "idempotency_conflict"}
        other = client.post("/v1/tasks", json={"message": "问题"},
                            headers={**auth(OTHER_ID), "Idempotency-Key": "key-1"})
        assert other.status_code == 202 and other.json()["taskId"] != first.json()["taskId"]
        # 终态后重放仍返回原 task（仍 202）
        wait_status(client, first.json()["taskId"], {"completed"})
        replayed = client.post("/v1/tasks", json={"message": "问题"}, headers=headers)
        assert replayed.status_code == 202 and replayed.json()["taskId"] == first.json()["taskId"]
        assert replayed.json()["status"] == "completed"


# ---- 5'. POST 准入与 /v1/chat 一致 ----

def test_create_admission_matches_chat(app_factory):
    from app.quota import QuotaConfig

    app = app_factory(FakeModel(*[reply("答")] * 4), quota=QuotaConfig(requests_per_minute=1))
    with TestClient(app) as client:
        assert create_task(client).status_code == 202
        limited = create_task(client, "第二个")
        assert limited.status_code == 429 and limited.json() == {"code": "rate_limited"}
        assert int(limited.headers["Retry-After"]) >= 1
        client.app.state.breaker.trip()
        blocked = create_task(client, "熔断中")
        assert blocked.status_code == 503 and blocked.json() == {"code": "agent_unavailable"}


# ---- 6. SSE 协议（wire 格式） ----

def test_event_stream_protocol_contract(app_factory):
    model = FakeModel(reply("", ("get_positions", {})), reply("浮盈 700 元。"))
    app = app_factory(model)
    with TestClient(app) as client:
        task_id = create_task(client, "我的平安银行浮盈多少？").json()["taskId"]
        snapshot = wait_status(client, task_id, {"completed"})
        events = collect_sse(client, f"/v1/tasks/{task_id}/events", headers=auth())
    head, stream = events[0], events[1:]
    # 第一条固定是 snapshot，没有 id 行，lastEventSeq 是回放边界
    assert head["event"] == "snapshot" and head["id"] is None
    assert head["data"]["taskId"] == task_id and head["data"]["status"] == "completed"
    assert head["data"]["partialAnswer"] == "浮盈 700 元。"
    assert head["data"]["error"] is None
    assert {"taskId", "conversationId", "status", "partialAnswer", "lastEventSeq", "usage", "toolCalls",
            "error"} <= set(head["data"])
    # 之后每条都有递增 id，data 去掉 type/seq，终态唯一且最后
    ids = [event["id"] for event in stream]
    assert ids == list(range(1, len(ids) + 1))
    assert head["data"]["lastEventSeq"] == ids[-1] == snapshot["lastEventSeq"]
    kinds = [event["event"] for event in stream]
    assert kinds[-1] == "done" and kinds.count("done") + kinds.count("error") == 1
    assert not any("type" in event["data"] and "seq" in event["data"] for event in stream)
    by_kind = {}
    for event in stream:
        by_kind.setdefault(event["event"], event["data"])
    assert by_kind["delta"]["text"] and by_kind["done"]["answer"] == "浮盈 700 元。"
    assert by_kind["done"]["usage"] == {"inputTokens": 200, "outputTokens": 40, "cachedTokens": 0}
    assert by_kind["tool_call"] == {"name": "get_positions", "args": {}}
    assert by_kind["tool_result"] == {"name": "get_positions", "ok": True, "error": None}
    assert by_kind["progress"]["status"] == "running" and by_kind["meta"]["prompt"] == prompts.load("system").ref


# ---- 7. 断开约 3 秒后重连（Last-Event-ID / after） ----

def test_disconnect_then_reconnect_with_last_event_id(app_factory):
    chunks = [str(index) for index in range(12)]
    model = SlowDeltaModel(chunks, delay=0.4)  # 任务约 4.8 秒，跨过断线和 3 秒等待
    app = app_factory(model)
    with TestClient(app) as client:
        task_id = create_task(client, "长任务").json()["taskId"]
        received = []
        with client.stream("GET", f"/v1/tasks/{task_id}/events", headers=auth()) as response:
            assert response.status_code == 200
            for item in iter_sse(response.iter_lines()):
                if "comment" in item:
                    continue
                received.append(item)
                if sum(1 for event in received if event["event"] == "delta") >= 2:
                    break  # 主动断开：任务在后台继续执行
        last_id = received[-1]["id"]
        assert last_id is not None
        time.sleep(3.0)
        # Last-Event-ID 重连：先 snapshot，然后只收 seq > last_id 的事件，最终到 done
        reconnected = collect_sse(client, f"/v1/tasks/{task_id}/events",
                                  headers={**auth(), "Last-Event-ID": str(last_id)})
        assert reconnected[0]["event"] == "snapshot" and reconnected[0]["id"] is None
        assert reconnected[0]["data"]["status"] in {"running", "completed"}
        replay_ids = [event["id"] for event in reconnected[1:]]
        assert all(seq > last_id for seq in replay_ids)
        assert replay_ids == sorted(set(replay_ids))
        assert reconnected[-1]["event"] == "done"
        assert reconnected[-1]["data"]["answer"] == "".join(chunks)
        # after query 复验：与 Last-Event-ID 重连收到的是同一批事件（query 优先于请求头）
        by_after = collect_sse(client, f"/v1/tasks/{task_id}/events?after={last_id}",
                               headers={**auth(), "Last-Event-ID": "0"})
        assert by_after[0]["event"] == "snapshot"
        assert [event["id"] for event in by_after[1:]] == replay_ids
        # 非法 Last-Event-ID 从头回放
        fresh = collect_sse(client, f"/v1/tasks/{task_id}/events",
                            headers={**auth(), "Last-Event-ID": "abc"})
        assert fresh[0]["event"] == "snapshot" and fresh[0]["data"]["status"] == "completed"
        assert [event["id"] for event in fresh[1:]] == list(range(1, fresh[0]["data"]["lastEventSeq"] + 1))
        assert fresh[-1]["event"] == "done"


# ---- 8. 终态任务重连 ----

def test_terminal_task_stream_replays_all_and_closes(app_factory):
    model = FakeModel(reply("", ("get_positions", {})), reply("浮盈 700 元。"))
    app = app_factory(model)
    with TestClient(app) as client:
        task_id = create_task(client, "我的平安银行浮盈多少？").json()["taskId"]
        snapshot = wait_status(client, task_id, {"completed"})
        events = collect_sse(client, f"/v1/tasks/{task_id}/events", headers=auth())
        assert [event["event"] for event in events][0] == "snapshot"
        assert events[0]["data"]["lastEventSeq"] == snapshot["lastEventSeq"]
        assert events[-1]["event"] == "done"
        # after=lastEventSeq：只拿 snapshot，流立即关闭
        only = collect_sse(client, f"/v1/tasks/{task_id}/events?after={snapshot['lastEventSeq']}",
                           headers=auth())
        assert len(only) == 1 and only[0]["event"] == "snapshot"
        # after=0 从头回放到终态
        fresh = collect_sse(client, f"/v1/tasks/{task_id}/events?after=0", headers=auth())
        assert [event["id"] for event in fresh[1:]] == list(range(1, snapshot["lastEventSeq"] + 1))
        # after 大于 lastEventSeq：不重放，只剩 snapshot
        beyond = collect_sse(client, f"/v1/tasks/{task_id}/events?after={snapshot['lastEventSeq'] + 100}",
                             headers=auth())
        assert len(beyond) == 1 and beyond[0]["event"] == "snapshot"


# ---- 9. 取消 ----

def test_cancel_via_delete(app_factory):
    model = SlowDeltaModel(["a"] * 50, delay=0.2)  # 约 10 秒，足够取消
    app = app_factory(model)
    with TestClient(app) as client:
        task_id = create_task(client, "长任务").json()["taskId"]
        wait_status(client, task_id, {"running"})
        started = time.monotonic()
        accepted = client.delete(f"/v1/tasks/{task_id}", headers=auth())
        assert accepted.status_code == 202 and accepted.json() == {"taskId": task_id, "status": "cancelling"}
        snapshot = wait_status(client, task_id, {"cancelled"}, timeout=2.0)
        assert time.monotonic() - started < 2.0
        assert snapshot["errorCode"] is None
        # 重复 DELETE 幂等
        again = client.delete(f"/v1/tasks/{task_id}", headers=auth())
        assert again.status_code == 200 and again.json() == {"taskId": task_id, "status": "cancelled"}
        # 事件流以 error(cancelled) 终结
        events = collect_sse(client, f"/v1/tasks/{task_id}/events", headers=auth())
        assert events[-1]["event"] == "error" and events[-1]["data"] == {"code": "cancelled"}


def test_delete_completed_task_is_conflict(app_factory):
    app = app_factory(FakeModel(reply("答")))
    with TestClient(app) as client:
        task_id = create_task(client).json()["taskId"]
        wait_status(client, task_id, {"completed"})
        response = client.delete(f"/v1/tasks/{task_id}", headers=auth())
    assert response.status_code == 409 and response.json() == {"code": "task_not_cancellable"}


# ---- 10. JWT 过期 ----

def test_expired_jwt_fails_task_with_auth_expired(app_factory):
    # exp 按整秒算，token 实际还能活 1～2 秒：至少 1 秒够创建任务、发出第一次模型调用，模型慢过 2 秒就一定过期了
    model = DelayedModel(2.4, reply("", ("get_positions", {})), reply("不应答"))
    app = app_factory(model)
    with TestClient(app) as client:
        created = create_task(client, "长任务", headers=auth(expires_in=2))
        assert created.status_code == 202
        task_id = created.json()["taskId"]
        # 原 token 已过期，用同用户的新 token 查询。模型要等 2.4 秒，上限比这个留足余量
        snapshot = wait_status(client, task_id, {"failed"}, timeout=6.0)
    assert snapshot["errorCode"] == "auth_expired"
    assert len(model.calls) == 1  # 过期后不再发起模型调用
    assert model.calls[0][0]  # 第一次调用确实发生过


# ---- 9'. 优雅退出 ----

def test_shutdown_interrupts_running_tasks(app_factory):
    model = SlowDeltaModel(["a"] * 50, delay=0.2)
    app = app_factory(model)
    with TestClient(app) as client:
        task_id = create_task(client, "长任务").json()["taskId"]
        wait_status(client, task_id, {"running"})
    # lifespan 退出时 registry.shutdown 把 running 任务标成 interrupted
    task = app.state.tasks.get(USER_ID, task_id)
    assert task is not None and task.status == "interrupted" and task._user is None


# ---- 11. SSE 并发连接上限 ----

def test_sse_connection_limit(app_factory):
    model = SlowDeltaModel(["a"] * 50, delay=0.2)
    app = app_factory(model, AGENT_TASK_SSE_MAX_PER_USER="1")
    with TestClient(app) as client:
        task_id = create_task(client, "长任务").json()["taskId"]
        wait_status(client, task_id, {"running"})
        with client.stream("GET", f"/v1/tasks/{task_id}/events", headers=auth()) as response:
            reader = SSEReader(response.iter_lines())
            assert reader.next_event()["event"] == "snapshot"
            blocked = client.get(f"/v1/tasks/{task_id}/events", headers=auth())
            assert blocked.status_code == 429 and blocked.json() == {"code": "too_many_streams"}
            assert blocked.headers["Retry-After"] == "60"
        # 第一条流关闭后连接数释放，可以重新打开
        with client.stream("GET", f"/v1/tasks/{task_id}/events", headers=auth()) as response:
            reader = SSEReader(response.iter_lines())
            assert reader.next_event()["event"] == "snapshot"


# ---- 12. 心跳 ----

def test_sse_heartbeat_pings_on_idle(app_factory):
    model = SlowDeltaModel(["a", "b"], delay=0.6)
    app = app_factory(model, AGENT_HEARTBEAT_S="0.1")
    with TestClient(app) as client:
        task_id = create_task(client, "慢任务").json()["taskId"]
        wait_status(client, task_id, {"running"})
        pings = 0
        saw_snapshot = False
        with client.stream("GET", f"/v1/tasks/{task_id}/events", headers=auth()) as response:
            for item in iter_sse(response.iter_lines()):
                if item.get("comment") == ": ping":
                    pings += 1
                elif item["event"] == "snapshot":
                    saw_snapshot = True
                if pings >= 1:
                    break
    assert saw_snapshot is True and pings >= 1


# ---- 列表/过滤/分页 ----

def test_list_filters_paginates_and_validates_params(app_factory):
    model = SlowDeltaModel(["答"], delay=0.4)
    app = app_factory(model)
    with TestClient(app) as client:
        completed = []
        for index in range(3):
            task_id = create_task(client, f"问{index}", conversationId=f"{index}" * 32).json()["taskId"]
            wait_status(client, task_id, {"completed"})
            completed.append(task_id)
        # 默认只列 active：都已 completed → 空
        assert client.get("/v1/tasks", headers=auth()).json() == {"items": [], "nextCursor": None}
        everything = client.get("/v1/tasks?status=all", headers=auth()).json()
        assert [item["taskId"] for item in everything["items"]] == list(reversed(completed))
        first_page = client.get("/v1/tasks", headers=auth(), params={"status": "completed", "limit": 2}).json()
        assert len(first_page["items"]) == 2 and first_page["nextCursor"]
        second_page = client.get("/v1/tasks", headers=auth(),
                                 params={"status": "completed", "limit": 2,
                                         "cursor": first_page["nextCursor"]}).json()
        assert len(second_page["items"]) == 1 and second_page["nextCursor"] is None
        assert set(second_page["items"][0]) == {"taskId", "conversationId", "status", "createdAt",
                                                "startedAt", "finishedAt", "lastEventSeq"}
        # 进行中的任务出现在默认/active/running 列表里
        running_id = create_task(client, "进行中", conversationId="f" * 32).json()["taskId"]
        wait_status(client, running_id, {"running"})
        for query in ({}, {"status": "active"}, {"status": "running"}):
            items = client.get("/v1/tasks", headers=auth(), params=query).json()["items"]
            assert [item["taskId"] for item in items] == [running_id], query
        # 非法参数
        assert client.get("/v1/tasks?status=bogus", headers=auth()).status_code == 400
        assert client.get("/v1/tasks?status=bogus", headers=auth()).json() == {"code": "invalid_status"}
        assert client.get("/v1/tasks?cursor=bogus", headers=auth()).json() == {"code": "invalid_cursor"}
        # nan/inf 能被 float() 接受，但不是合法游标（否则会返回空页而不是 400）
        for bad in ("nan", "inf", "-inf", "1e999"):
            response = client.get("/v1/tasks", headers=auth(), params={"cursor": f"{bad}:{'a' * 32}"})
            assert response.status_code == 400 and response.json() == {"code": "invalid_cursor"}, bad
        assert client.get("/v1/tasks?limit=0", headers=auth()).status_code == 422
        assert client.get("/v1/tasks?limit=51", headers=auth()).status_code == 422


# ---- 11. 任务级授权（ADR 0029） ----

def test_task_creation_exchanges_a_grant_and_revokes_it_at_the_end(app_factory):
    with TestClient(app_factory(FakeModel(reply("回答")))) as client:
        task_id = create_task(client, "问题").json()["taskId"]
        wait_status(client, task_id, {"completed"})
        grants = app_factory.grants
        assert grants.created == 1
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not all(g["revoked"] for g in grants.grants.values()):
            time.sleep(0.02)
        assert all(g["revoked"] for g in grants.grants.values())
        assert next(iter(grants.grants.values()))["task_id"] == task_id


def test_chat_endpoint_does_not_create_grants(app_factory):
    with TestClient(app_factory(FakeModel(reply("回答")))) as client:
        assert client.post("/v1/chat", json={"message": "问题"}, headers=auth()).status_code == 200
        assert app_factory.grants.created == 0


def test_grant_exchange_failures_map_to_http_errors(app_factory):
    with TestClient(app_factory(FakeModel(reply("回答")))) as client:
        grants = app_factory.grants
        grants.create_status, grants.create_code = 401, "unauthenticated"
        response = create_task(client, "问题")
        assert (response.status_code, response.json()) == (401, {"code": "auth_expired"})
        grants.create_status, grants.create_code = 409, "task_grant_revoked"
        response = create_task(client, "问题")
        assert (response.status_code, response.json()) == (409, {"code": "task_grant_conflict"})
        grants.create_status, grants.create_code = 503, "internal"
        response = create_task(client, "问题")
        assert (response.status_code, response.json()) == (503, {"code": "backend_unavailable"})
        assert response.headers["retry-after"] == "5"
        # 没有创建出任务
        assert client.get("/v1/tasks?status=all", headers=auth()).json()["items"] == []
