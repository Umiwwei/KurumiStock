"""任务级令牌（ADR 0029 F1）：任务创建时换授权、用任务令牌执行、运行中续签、auth_expired、撤销与清理。

Java 用 tests/conftest.py 的 GrantJava 模拟；日志、事件、数据库里不能出现令牌原文。
"""

import asyncio
import json
import logging
import time
import uuid

import httpx
import psycopg
import pytest

from app.auth import CurrentUser
from app.graph.turn import TurnLimits
from app.journal import TurnJournal
from app.journal_migrate import migrate
from app.kurumi.client import KurumiClient
from app.memory import ConversationStore
from app.prompts import Prompt
from app.runner import TurnRunner
from app.task_grants import GrantInactive, GrantRejected, GrantUnavailable, TaskGrantClient
from app.tasks import TASK_ID_NAMESPACE, TaskRegistry, TaskRejected
from app.tools.registry import ToolExecutor
from app.tracing import NoopTracer
from tests.conftest import TEST_SERVICE_TOKEN, FakeModel, GrantJava, make_token, reply

pytestmark = pytest.mark.anyio
POSITIONS = {"items": [{"stockNumber": "000001", "stockName": "平安银行", "quantity": 1000, "costPrice": 10.5,
                        "costValue": 10500, "lastPrice": 11.2, "marketValue": 11200, "priceTime": None,
                        "unrealizedPnl": 700, "unrealizedPnlPct": 6.67}]}


class Business:
    """业务接口的模拟：记录每次请求带的令牌；unauthorized 非空时对这些令牌返回 401。"""

    def __init__(self):
        self.bearers: list[str] = []
        self.reject: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        self.bearers.append(bearer)
        if bearer in self.reject:
            return httpx.Response(401, json={"type": "about:blank", "title": "x", "status": 401,
                                             "code": "unauthenticated"})
        if request.url.path.endswith("/positions"):
            return httpx.Response(200, json=POSITIONS)
        return httpx.Response(200, json={"items": []})


def delegation(user_id: int = 1001, expires_in: int = 600) -> str:
    return make_token(user_id, expires_in=expires_in)


def user_of(token: str | None = None, user_id: int = 1001) -> CurrentUser:
    return CurrentUser(user_id, "alice", False, token or delegation(user_id))


class Env:
    def __init__(self, http, java: GrantJava, business: Business):
        self.http, self.java, self.business = http, java, business
        self.registries: list[TaskRegistry] = []

    def registry(self, model, *, journal=None, grants: GrantJava | None = None, **kwargs) -> TaskRegistry:
        options = {"enabled": True, "concurrency": 4, "max_per_user": 2, "journal": journal,
                   "renew_margin_s": 300.0, "renew_backoff_s": 0.05, "renew_min_interval_s": 0.05}
        options.update(kwargs)
        client = KurumiClient(self.http, TEST_SERVICE_TOKEN)
        runner = TurnRunner(model=model, tools=ToolExecutor(client), memory=journal or ConversationStore(),
                            prompt=Prompt("system", 7, "系统提示"), tracer=NoopTracer(), limits=TurnLimits())
        instance = TaskRegistry(runner, grants=TaskGrantClient(client, retry_delay_s=0.0), **options)
        self.registries.append(instance)
        return instance


@pytest.fixture
async def env():
    business = Business()
    java = GrantJava(business)
    async with httpx.AsyncClient(base_url="http://kurumi.test", transport=httpx.MockTransport(java)) as http:
        instance = Env(http, java, business)
        yield instance
        for registry in instance.registries:
            await registry.shutdown()


async def wait_for(predicate, *, timeout: float = 3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        await asyncio.sleep(0.01)
    raise AssertionError("等待超时")


def only_grant(java: GrantJava) -> tuple[str, dict]:
    assert len(java.grants) == 1
    return next(iter(java.grants.items()))


# ---- 换取与执行 ----


async def test_task_exchanges_delegation_and_runs_on_the_task_token(env):
    delegated = delegation()
    tasks = env.registry(FakeModel(reply("", ("get_positions", {})), reply("好")))
    task, created = await tasks.create(user_of(delegated), "查持仓", None)
    assert created
    grant_id, grant = only_grant(env.java)
    assert grant["delegation"] == delegated and grant["task_id"] == task.id
    assert grant["scopes"] == ["read", "memory"]  # 不含 propose
    await task._worker
    assert task.status == "completed"
    # 工具调用用的是任务令牌，委托只用来换取、之后不再出现
    assert env.business.bearers and all(b.startswith("task-token-") for b in env.business.bearers)
    assert delegated not in env.business.bearers
    # 终态后撤销授权，任务对象不再持有凭据
    await wait_for(lambda: env.java.grants[grant_id]["revoked"])
    assert task._credentials is None and task._user is None


async def test_background_task_does_not_offer_write_tools(env):
    tasks = env.registry(FakeModel(reply("好")))
    task, _ = await tasks.create(user_of(), "买入平安银行 100 股", None)
    await task._worker
    assert task.status == "completed"
    # 任务令牌没有 propose：任务运行时 allow_writes 关闭，模型拿不到写工具
    calls = tasks._runner.model.calls
    assert calls and not any(name and name.startswith(("place_", "cancel_", "add_to_", "remove_from_"))
                             for name in (calls[0][1] or []))


async def test_chat_tasks_keep_the_delegation_and_get_no_grant(env):
    delegated = delegation()
    tasks = env.registry(FakeModel(reply("", ("get_positions", {})), reply("好")))
    task, _ = await tasks.create(user_of(delegated), "查持仓", None, internal=True)
    await task._worker
    assert env.java.created == 0 and env.java.calls == []
    assert set(env.business.bearers) == {delegated}


async def test_task_id_is_derived_from_user_and_idempotency_key(env):
    tasks = env.registry(FakeModel(reply("好"), reply("好"), reply("好")))
    first, _ = await tasks.create(user_of(), "问", None, idempotency_key="key-1")
    assert first.id == uuid.uuid5(TASK_ID_NAMESPACE, "1001:key-1").hex
    # 同键重放返回同一个任务，不重复换授权
    again, created = await tasks.create(user_of(), "问", None, idempotency_key="key-1")
    assert not created and again.id == first.id and env.java.created == 1
    other_user, _ = await tasks.create(user_of(user_id=1002), "问", None, idempotency_key="key-1")
    assert other_user.id != first.id
    # 没有 key 的请求没有重试语义，每次新建
    a, _ = await tasks.create(user_of(user_id=1003), "问", None)
    b, _ = await tasks.create(user_of(user_id=1003), "问", None, internal=True)
    assert a.id != b.id


async def test_exchange_failures_map_to_task_rejections_without_creating_a_task(env):
    tasks = env.registry(FakeModel(reply("好")))
    env.java.create_status, env.java.create_code = 409, "task_grant_conflict"
    with pytest.raises(TaskRejected, match="task_grant_conflict"):
        await tasks.create(user_of(), "问", None)
    env.java.create_status, env.java.create_code = 401, "unauthenticated"
    with pytest.raises(TaskRejected, match="auth_expired"):
        await tasks.create(user_of(), "问", None)
    env.java.create_status, env.java.create_code = 403, "forbidden"
    with pytest.raises(TaskRejected, match="task_grant_rejected"):
        await tasks.create(user_of(), "问", None)
    env.java.create_status, env.java.create_code = 503, "internal"
    with pytest.raises(TaskRejected, match="backend_unavailable"):
        await tasks.create(user_of(), "问", None)
    assert tasks.list(1001)[0] == []


async def test_already_expired_grant_is_rejected_at_creation_and_revoked(env):
    env.java.not_after_in = -1
    tasks = env.registry(FakeModel(reply("好")))
    with pytest.raises(TaskRejected, match="auth_expired"):
        await tasks.create(user_of(), "问", None)
    assert all(g["revoked"] for g in env.java.grants.values())


async def test_cancel_revokes_the_grant(env):
    class Blocking:
        name = "blocking"
        calls = 0

        async def stream(self, messages, tools, max_tokens):
            Blocking.calls += 1
            await asyncio.sleep(30)
            yield None

    tasks = env.registry(Blocking())
    task, _ = await tasks.create(user_of(), "长任务", None)
    await wait_for(lambda: task.status == "running" and Blocking.calls == 1)
    grant_id, _ = only_grant(env.java)
    assert not env.java.grants[grant_id]["revoked"]
    await tasks.cancel(1001, task.id)
    await wait_for(lambda: task.status == "cancelled")
    await wait_for(lambda: env.java.grants[grant_id]["revoked"])


# ---- 续签与 auth_expired ----


class SlowModel:
    """第一次调用先等一会儿再按脚本回复，让令牌在中途到期/被撤销。"""

    name = "slow"

    def __init__(self, delay: float, *script):
        self.delay = delay
        self.inner = FakeModel(*script)

    @property
    def calls(self):
        return self.inner.calls

    async def stream(self, messages, tools, max_tokens):
        if not self.inner.calls:
            await asyncio.sleep(self.delay)
        async for item in self.inner.stream(messages, tools, max_tokens):
            yield item


async def test_token_is_renewed_before_expiry_and_later_calls_use_the_new_token(env):
    env.java.ttl_s = 2
    tasks = env.registry(SlowModel(1.4, reply("", ("get_positions", {})), reply("好")), renew_margin_s=1.5)
    task, _ = await tasks.create(user_of(), "查持仓", None)
    await task._worker
    assert task.status == "completed"
    assert env.java.renewed >= 1
    # 续签发生在第一次模型调用期间：之后的工具调用已经在用换过的令牌
    assert env.business.bearers[0] != "task-token-1"
    # 续签不会延长 not_after（GrantJava 的 not_after 固定，令牌 exp 不超过它）
    _, grant = only_grant(env.java)
    assert task._grant_not_after == pytest.approx(grant["not_after"])


async def test_renewal_401_fails_the_task_with_auth_expired_and_does_not_retry(env):
    env.java.ttl_s = 2
    model = SlowModel(1.4, reply("", ("get_positions", {})), reply("不应答"))
    tasks = env.registry(model, renew_margin_s=1.5)
    task, _ = await tasks.create(user_of(), "长任务", None)
    grant_id, _ = only_grant(env.java)
    env.java.grants[grant_id]["revoked"] = True  # 另一方撤销了授权
    await task._worker
    assert (task.status, task.error_code) == ("failed", "auth_expired")
    assert len(model.calls) == 1  # 续签 401 之后不再发起新的模型/工具调用
    assert env.java.renewed == 0
    assert env.business.bearers == []
    assert task.events[-1]["code"] == "auth_expired"


async def test_renewal_5xx_is_retried_with_backoff_and_does_not_fail_the_task(env):
    env.java.ttl_s = 2
    env.java.renew_status = 503
    tasks = env.registry(SlowModel(1.6, reply("", ("get_positions", {})), reply("好")), renew_margin_s=1.5,
                         renew_backoff_s=0.05)
    task, _ = await tasks.create(user_of(), "查持仓", None)
    renew = f"POST /internal/agent/task-grants/{only_grant(env.java)[0]}/renew"
    await wait_for(lambda: env.java.calls.count(renew) >= 2)
    env.java.renew_status = None  # Java 恢复
    await task._worker
    assert task.status == "completed" and task.error_code is None
    assert env.java.renewed >= 1


async def test_tool_401_triggers_an_immediate_check_and_retry_with_the_new_token(env):
    # 令牌被 Java 拒绝（例如轮换）但授权还有效：续签后用新令牌重试一次，任务照常完成
    tasks = env.registry(FakeModel(reply("", ("get_positions", {})), reply("好")))
    env.business.reject = {"task-token-1"}
    task, _ = await tasks.create(user_of(), "查持仓", None)
    await task._worker
    assert task.status == "completed"
    assert env.business.bearers[:2] == ["task-token-1", "task-token-2"]
    assert task.tool_calls[0]["ok"] is True


async def test_tool_401_with_revoked_grant_ends_the_task_as_auth_expired(env):
    model = FakeModel(reply("", ("get_positions", {})), reply("不应答"))
    tasks = env.registry(model)
    env.business.reject = {"task-token-1"}
    task, _ = await tasks.create(user_of(), "查持仓", None)
    grant_id, _ = only_grant(env.java)
    env.java.grants[grant_id]["revoked"] = True
    await task._worker
    assert (task.status, task.error_code) == ("failed", "auth_expired")
    assert len(model.calls) == 1


# ---- 持久化：只存引用 ----


@pytest.fixture
def state_db(eval_db):
    with eval_db.scratch_db() as url:
        migrate(url)
        yield url


def rows(url: str, query: str, *args):
    with psycopg.connect(url) as conn:
        return conn.execute(query, args).fetchall()


def dump_runtime(url: str) -> str:
    with psycopg.connect(url) as conn:
        tables = ("task_projection", "turn_event")
        return json.dumps([conn.execute(f"select row_to_json(t)::text from agent_runtime.{t} t").fetchall()
                           for t in tables], ensure_ascii=False)


async def test_task_row_stores_only_the_grant_reference_and_never_a_token(env, state_db, caplog):
    caplog.set_level(logging.DEBUG)
    delegated = delegation()
    journal = TurnJournal(state_db)
    try:
        tasks = env.registry(FakeModel(reply("", ("get_positions", {})), reply("好")), journal=journal)
        task, _ = await tasks.create(user_of(delegated), "查持仓", None)
        grant_id, grant = only_grant(env.java)
        stored = rows(state_db, "select grant_id, extract(epoch from grant_not_after) from "
                                "agent_runtime.task_projection where task_id=%s", task.id)
        assert stored[0][0] == grant_id and float(stored[0][1]) == pytest.approx(grant["not_after"], abs=1)
        await task._worker
        await wait_for(lambda: env.java.grants[grant_id]["revoked"])
        # 撤销成功后引用清掉；库里、日志里没有委托或任务令牌原文
        await wait_for(lambda: rows(state_db, "select grant_id from agent_runtime.task_projection "
                                              "where task_id=%s", task.id)[0][0] is None)
        everything = dump_runtime(state_db) + caplog.text
        assert delegated not in everything and "task-token-" not in everything
    finally:
        await env.registries[-1].shutdown()
        await journal.aclose()


async def test_creation_failure_revokes_the_orphan_grant_and_a_retry_succeeds(env, state_db, monkeypatch):
    journal = TurnJournal(state_db)
    try:
        tasks = env.registry(FakeModel(reply("好")), journal=journal)
        original = TurnJournal.create
        failing = {"on": True}

        def create(self, *args, **kwargs):
            if failing["on"]:
                raise RuntimeError("数据库故障")
            return original(self, *args, **kwargs)

        monkeypatch.setattr(TurnJournal, "create", create)
        with pytest.raises(RuntimeError):
            await tasks.create(user_of(), "问", None, idempotency_key="retry-key")
        (first_id, first), = env.java.grants.items()
        assert first["revoked"]  # 孤儿授权已撤销
        failing["on"] = False
        task, created = await tasks.create(user_of(), "问", None, idempotency_key="retry-key")
        assert created and task.id == first["task_id"]  # 同键重试派生出同一个 task_id
        live = [g for g in env.java.grants.values() if not g["revoked"]]
        assert len(live) == 1 and env.java.created == 2
        await task._worker
    finally:
        await env.registries[-1].shutdown()
        await journal.aclose()


async def test_rejected_creation_revokes_the_grant(env, state_db):
    journal = TurnJournal(state_db)
    try:
        tasks = env.registry(FakeModel(reply("好")), journal=journal, max_per_user=1)
        # 另一个进程里的活动任务只在库里：内存预检看不到，库里的事务才拒绝
        with psycopg.connect(state_db) as conn:
            conn.execute("insert into agent_runtime.task_projection "
                         "(task_id,user_id,conversation_id,owner_id,status,request_hash,snapshot) "
                         "values ('t-other',1001,'c-other','x','running','h','{}'::jsonb)")
        with pytest.raises(TaskRejected, match="task_limit_exceeded"):
            await tasks.create(user_of(), "问", None)
        assert env.java.created == 1 and all(g["revoked"] for g in env.java.grants.values())
    finally:
        await env.registries[-1].shutdown()
        await journal.aclose()


async def test_failed_revoke_is_retried_by_the_sweep(env, state_db):
    journal = TurnJournal(state_db)
    try:
        tasks = env.registry(FakeModel(reply("好")), journal=journal)
        env.java.revoke_status = 500
        task, _ = await tasks.create(user_of(), "问", None)
        await task._worker
        await asyncio.gather(*tasks._finalizers, return_exceptions=True)
        grant_id, _ = only_grant(env.java)
        assert not env.java.grants[grant_id]["revoked"]  # Java 当时不可用
        assert rows(state_db, "select grant_id from agent_runtime.task_projection where task_id=%s", task.id) \
            == [(grant_id,)]  # 引用保留，等清扫
        env.java.revoke_status = None
        await tasks.sweep_grants()
        assert env.java.grants[grant_id]["revoked"]
        assert rows(state_db, "select grant_id from agent_runtime.task_projection where task_id=%s", task.id) \
            == [(None,)]
    finally:
        await env.registries[-1].shutdown()
        await journal.aclose()


async def test_restart_interrupts_active_task_and_sweep_revokes_its_grant(env, state_db):
    from app.tasks import Task

    grant_id = "00000000-0000-4000-8000-0000000000aa"
    env.java.grants[grant_id] = {"task_id": "x", "scopes": ["read"], "revoked": False,
                                 "not_after": time.time() + 3600, "delegation": "d"}
    journal = TurnJournal(state_db)
    task = Task(uuid.uuid4().hex, 1001, uuid.uuid4().hex, "长任务", status="running", _grant_id=grant_id,
                _grant_not_after=time.time() + 3600)
    journal.create(task, None, 2)
    journal.close()  # 模拟上个进程没有执行 shutdown 就退出
    journal2 = TurnJournal(state_db)
    try:
        restarted = env.registry(FakeModel(reply("好")), journal=journal2)
        assert restarted.get(1001, task.id).status == "interrupted"
        assert not env.java.grants[grant_id]["revoked"]
        await restarted.sweep_grants()
        assert env.java.grants[grant_id]["revoked"]
        assert rows(state_db, "select grant_id from agent_runtime.task_projection where task_id=%s", task.id) \
            == [(None,)]
    finally:
        await env.registries[-1].shutdown()
        await journal2.aclose()


async def test_conversation_delete_revokes_grants_including_unrevoked_leftovers(env, state_db):
    journal = TurnJournal(state_db)
    try:
        tasks = env.registry(FakeModel(reply("好")), journal=journal)
        env.java.revoke_status = 500
        task, _ = await tasks.create(user_of(), "问", None)
        await task._worker
        await asyncio.gather(*tasks._finalizers, return_exceptions=True)
        grant_id, _ = only_grant(env.java)
        env.java.revoke_status = None
        await tasks.cancel_conversation(1001, task.conversation_id)
        assert env.java.grants[grant_id]["revoked"]
    finally:
        await env.registries[-1].shutdown()
        await journal.aclose()


# ---- 客户端分类 ----


def client_for(handler) -> TaskGrantClient:
    http = httpx.AsyncClient(base_url="http://kurumi.test", transport=httpx.MockTransport(handler))
    return TaskGrantClient(KurumiClient(http, TEST_SERVICE_TOKEN), retry_delay_s=0.0)


def problem(status: int, code: str):
    return lambda request: httpx.Response(status, json={"type": "x", "title": "x", "status": status, "code": code})


async def test_client_distinguishes_inactive_rejected_and_unavailable():
    with pytest.raises(GrantInactive):
        await client_for(problem(401, "task_grant_inactive")).renew("00000000-0000-4000-8000-000000000001")
    # 其他 401（服务令牌不对）不是授权失效，不能让任务 auth_expired
    with pytest.raises(GrantRejected):
        await client_for(problem(401, "service_unauthorized")).renew("00000000-0000-4000-8000-000000000001")
    with pytest.raises(GrantRejected):
        await client_for(problem(409, "task_grant_revoked")).exchange("d", "t")
    for status in (500, 503):
        with pytest.raises(GrantUnavailable):
            await client_for(problem(status, "internal")).renew("00000000-0000-4000-8000-000000000001")

    def broken(request):
        raise httpx.ConnectError("boom")

    with pytest.raises(GrantUnavailable):
        await client_for(broken).revoke("00000000-0000-4000-8000-000000000001")
    # 响应不符合契约也是临时故障，不是授权失效
    with pytest.raises(GrantUnavailable):
        await client_for(lambda r: httpx.Response(200, json={"unexpected": 1})).renew(
            "00000000-0000-4000-8000-000000000001")


async def test_exchange_retries_transient_failures_with_the_same_request():
    seen = []

    def handler(request):
        seen.append(request.headers["authorization"])
        if len(seen) < 3:
            return httpx.Response(503, json={"type": "x", "title": "x", "status": 503, "code": "internal"})
        return httpx.Response(200, json={"grantId": "g", "token": "t", "expiresAt": 2, "notAfter": 3})

    credentials = await client_for(handler).exchange("the-delegation", "task")
    assert len(seen) == 3 and set(seen) == {"Bearer the-delegation"}
    assert (credentials.grant_id, credentials.token) == ("g", "t")
    assert "the-delegation" not in repr(credentials) and "t" != repr(credentials)


# ---- 审阅意见 #2：同一委托的重放与并发 ----


async def test_replay_with_the_same_key_and_delegation_returns_the_original_task_without_a_new_grant(env):
    delegated = delegation()
    tasks = env.registry(FakeModel(reply("好")))
    first, _ = await tasks.create(user_of(delegated), "问", None, idempotency_key="same-key")
    await first._worker
    again, created = await tasks.create(user_of(delegated), "问", None, idempotency_key="same-key")
    assert not created and again.id == first.id and env.java.created == 1


async def test_one_delegation_cannot_start_a_second_task(env):
    # ADR 0029：同一个委托只能换给一个任务，前端每次创建任务都要换新委托
    delegated = delegation()
    tasks = env.registry(FakeModel(reply("好"), reply("好")))
    await tasks.create(user_of(delegated), "问", None)
    with pytest.raises(TaskRejected, match="task_grant_conflict"):
        await tasks.create(user_of(delegated), "另一个问题", None)


async def test_concurrent_replays_share_one_grant_and_do_not_revoke_the_running_task(env, state_db):
    journal = TurnJournal(state_db)
    try:
        delegated = delegation()

        class SlowStart(FakeModel):
            async def stream(self, messages, tools, max_tokens):
                await asyncio.sleep(0.4)
                async for item in super().stream(messages, tools, max_tokens):
                    yield item

        tasks = env.registry(SlowStart(reply("好")), journal=journal)
        results = await asyncio.gather(*(tasks.create(user_of(delegated), "问", None, idempotency_key="race-key")
                                         for _ in range(3)))
        assert len({task.id for task, _ in results}) == 1 and sum(created for _, created in results) == 1
        assert env.java.created == 1 and len(env.java.grants) == 1
        # 落库的任务正在用这份授权：重放的请求不能把它当孤儿撤销
        grant_id, grant = only_grant(env.java)
        assert not grant["revoked"]
        task = results[0][0]
        await task._worker
        assert (task.status, task.error_code) == ("completed", None)
        await wait_for(lambda: env.java.grants[grant_id]["revoked"])
    finally:
        await env.registries[-1].shutdown()
        await journal.aclose()


# ---- 审阅意见 #3：清扫不能抢在记忆抽取之前撤销 ----


async def test_sweep_does_not_revoke_a_grant_that_is_waiting_for_memory_extraction(env, state_db):
    release = asyncio.Event()

    class Memories:
        async def load(self, user, *, deadline=None):
            return None

        def schedule(self, *args, **kwargs):
            pass

        async def wait_idle(self, user_id, *, timeout=None):
            await release.wait()

    journal = TurnJournal(state_db)
    try:
        tasks = env.registry(FakeModel(reply("好")), journal=journal)
        tasks._runner.memories = Memories()
        task, _ = await tasks.create(user_of(), "问", None)
        await task._worker
        grant_id, _ = only_grant(env.java)
        await wait_for(lambda: task.id in tasks._revoking)
        # 终态已写入、授权还在等抽取：每分钟的清扫跑一轮也不能撤销它
        await tasks.sweep_grants()
        assert not env.java.grants[grant_id]["revoked"]
        release.set()
        await wait_for(lambda: env.java.grants[grant_id]["revoked"])
        await wait_for(lambda: task.id not in tasks._revoking)
    finally:
        release.set()
        await env.registries[-1].shutdown()
        await journal.aclose()


# ---- 审阅意见 #6：Java 不可用时清扫尽快放弃，不拖慢启动 ----


async def test_sweep_gives_up_for_this_round_when_java_is_unavailable(env, state_db):
    from app.tasks import Task

    journal = TurnJournal(state_db)
    try:
        for index in range(5):
            task = Task(uuid.uuid4().hex, 1001, uuid.uuid4().hex, "旧任务", status="completed",
                        _grant_id=f"00000000-0000-4000-8000-0000000001{index:02d}")
            journal.create(task, None, 99)
        tasks = env.registry(FakeModel(reply("好")), journal=journal)
        env.java.revoke_status = 503
        await tasks.sweep_grants()
        # 第一条重试了几次就放弃这一轮：不是 5 条 × 每条重试
        assert len([c for c in env.java.calls if c.startswith("DELETE")]) == 3
        env.java.revoke_status = None
        await tasks.sweep_grants()
        assert rows(state_db, "select count(*) from agent_runtime.task_projection where grant_id is not null") == [(0,)]
    finally:
        await env.registries[-1].shutdown()
        await journal.aclose()


# ---- 整个应用：启动清扫、HTTP 创建与会话删除 ----


def test_app_sweeps_leftover_grants_at_startup_and_revokes_on_conversation_delete(state_db, settings):
    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    from app.main import create_app
    from app.tasks import Task

    java = GrantJava(Business())
    leftover = "00000000-0000-4000-8000-0000000002aa"
    java.grants[leftover] = {"task_id": "x", "scopes": ["read"], "revoked": False, "not_after": time.time() + 3600,
                             "delegation": "d", "jti": "j"}
    journal = TurnJournal(state_db)
    journal.create(Task(uuid.uuid4().hex, 1001, uuid.uuid4().hex, "旧任务", status="completed", _grant_id=leftover),
                   None, 99)
    journal.close()
    configured = settings.model_copy(update={"agent_db_url": SecretStr(state_db), "tasks_enabled": True})
    app = create_app(configured, model=FakeModel(reply("回答")), transport=httpx.MockTransport(java))
    headers = {"Authorization": f"Bearer {make_token(1001)}"}

    def wait(predicate):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not predicate():
            time.sleep(0.02)
        assert predicate()

    with TestClient(app) as client:
        wait(lambda: java.grants[leftover]["revoked"])  # 启动后的第一轮清扫
        created = client.post("/v1/tasks", json={"message": "问题"}, headers=headers)
        assert created.status_code == 202
        task_id, conversation = created.json()["taskId"], created.json()["conversationId"]
        wait(lambda: client.get(f"/v1/tasks/{task_id}", headers=headers).json()["status"] == "completed")
        wait(lambda: len(java.grants) == 2 and all(g["revoked"] for g in java.grants.values()))
        assert client.delete(f"/v1/conversations/{conversation}", headers=headers).status_code == 204
        remaining = client.get("/v1/tasks?status=all", headers=headers).json()["items"]
        assert task_id not in [item["taskId"] for item in remaining]


# ---- 审阅意见 #8：续签有最小间隔，不会空转 ----


async def test_renewal_respects_the_minimum_interval_when_margin_exceeds_token_lifetime(env):
    env.java.ttl_s = 2
    # 续签余量比令牌寿命还长（比如两边时钟偏差很大）：每次都「该续签了」，也只能按最小间隔来
    tasks = env.registry(SlowModel(1.3, reply("好")), renew_margin_s=1000, renew_min_interval_s=0.4)
    task, _ = await tasks.create(user_of(), "问", None)
    await task._worker
    assert 1 <= env.java.renewed <= 3
