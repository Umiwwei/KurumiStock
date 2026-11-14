"""checkpoint 与恢复协议（ADR 0029 F2）：第 5 条故障窗口表 15 项逐项验证。

真实 PostgreSQL + 假模型。「进程死掉」用 kill 注入：在指定的写入点之前/之后，同时断开日志库和 saver 的连接
（旧进程此后任何写入都失败，会话级租约随连接释放），再用新的日志、saver、任务注册表在同一个库上「重启」。
断点之前落库的内容和真实 SIGKILL 一样原样保留；真实进程的 kill 在活体检查里另外验证（PR 描述）。
"""

import asyncio
import contextlib
import json
import time
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import httpx
import psycopg
import pytest

from app.auth import CurrentUser
from app.budget import BudgetedModel, MonthlyBudget, Prices
from app.checkpointing import open_saver
from app.graph.turn import EXPIRED_RESULT, RECOVERY_NOTICE, TurnLimits
from app.journal import USAGE_RETENTION_DAYS, EpochLost, TurnJournal
from app.kurumi.client import KurumiClient
from app.model import ModelUsage, TextDelta
from app.prompts import Prompt
from app.quota import TZ, DailyTokenBudget, JournalUsageStore
from app.runner import TurnRunner
from app.task_grants import TaskGrantClient
from app.tasks import Task, TaskRegistry
from app.tools.registry import ToolExecutor
from app.tracing import NoopTracer
from tests.conftest import TEST_SERVICE_TOKEN, GrantJava, make_token, reply

pytestmark = pytest.mark.anyio
task_url_for_debug: list[str] = []
debug_rigs: list = []
POSITIONS = '{"items": []}'


class Killed(BaseException):
    """模拟进程在这里死掉。BaseException：不被业务代码里的 except Exception 吞掉。"""


class Hang:
    """模型调用到这里挂住（等着被 kill）。"""


HANG = Hang()


class ScriptedModel:
    """按脚本回复；脚本项可以是 ModelResponse、异常、HANG，或 ("partial", 文字)：先推一段 delta 再挂住。"""

    name = "fake-model"

    def __init__(self, *script):
        self.script = list(script)
        self.calls = []

    async def stream(self, messages, tools, max_tokens):
        self.calls.append(([dict(m) for m in messages], [t.name for t in tools] if tools else None, max_tokens))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, tuple) and item[0] == "partial":
            yield TextDelta(item[1])
            await asyncio.Event().wait()
        if item is HANG:
            await asyncio.Event().wait()
        if item.text:
            yield TextDelta(item.text)
        yield item


class Java:
    """Java 的模拟：任务授权接口走 GrantJava，业务接口返回空持仓；可以让业务接口挂住、统计调用次数。"""

    def __init__(self):
        self.business_calls = 0
        self.hang_business = False
        self.grant = GrantJava(self._business)

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.hang_business and not request.url.path.startswith("/internal/agent/task-grants"):
            self.business_calls += 1
            await asyncio.Event().wait()
        return self.grant(request)

    def _business(self, request: httpx.Request) -> httpx.Response:
        self.business_calls += 1
        return httpx.Response(200, json=json.loads(POSITIONS))


class Rig:
    """一个「Agent 进程」：日志、saver、runner、任务注册表。"""

    def __init__(self, url: str, model, java: Java, *, budget_file=None, limits: TurnLimits | None = None,
                 quota: tuple[int, int] | None = None, **registry):
        self.url, self.model, self.java = url, model, java
        # (普通用户日额度, 管理员日额度)：给了就用持久的日额度（usage_daily），和正式服务一样
        self.quota = quota
        self.budget = (MonthlyBudget(Decimal(100), Prices(Decimal(2), Decimal("0.04"), Decimal(8)), budget_file)
                       if budget_file else None)
        self.limits = limits or TurnLimits(max_tool_calls=8, max_output_tokens=4096)
        self.registry_options = {"enabled": True, "concurrency": 4, "max_per_user": 2, "renew_backoff_s": 0.01,
                                 "renew_min_interval_s": 0.05, "recovery_auth_retry_s": 0.5, **registry}
        self.http = None
        self.loop = None
        self.dead = False

    async def start(self) -> "Rig":
        self.loop = asyncio.get_running_loop()
        self.journal = TurnJournal(self.url)
        self.saver = await open_saver(self.url)
        self.saver.on_committed = lambda thread_id, checkpoint_id: self.journal.acall(
            "checkpoint_committed", thread_id, checkpoint_id)
        self.http = httpx.AsyncClient(base_url="http://java.test", transport=httpx.MockTransport(self._to_java))
        client = KurumiClient(self.http, TEST_SERVICE_TOKEN)
        model = BudgetedModel(self.model, self.budget) if self.budget else self.model
        self.runner = TurnRunner(model=model, tools=ToolExecutor(client), memory=self.journal,
                                 prompt=Prompt("system", 2, "测试"), tracer=NoopTracer(), limits=self.limits,
                                 checkpointer=self.saver)
        if self.quota is not None:
            self.runner.budget = DailyTokenBudget(*self.quota, store=JournalUsageStore(self.journal))
        self.tasks = TaskRegistry(self.runner, journal=self.journal, grants=TaskGrantClient(client, retry_delay_s=0),
                                  **self.registry_options)
        return self

    async def _to_java(self, request: httpx.Request) -> httpx.Response:
        if self.dead:
            raise httpx.ConnectError("进程已经死了")
        return await self.java(request)

    def user(self, user_id: int = 1001) -> CurrentUser:
        return CurrentUser(user_id, "alice", False, make_token(user_id, expires_in=3000),
                           expires_at=time.time() + 3000)

    async def submit(self, text: str = "查持仓", **kwargs) -> Task:
        task, _ = await self.tasks.create(self.user(), text, None, **kwargs)
        return task

    def kill_now(self) -> None:
        """断开两个连接、切断对 Java 的访问。同步，日志线程和事件循环线程里都能调用。"""
        self.dead = True
        self.saver.conn.pgconn.finish()
        self.journal._conn.close()

    async def kill(self) -> None:
        """进程死掉：断开连接（此后旧进程的写入全部失败），丢弃所有 worker。落库的东西原样保留。"""
        self.kill_now()
        workers = [t._worker for t in self.tasks._tasks.values() if t._worker is not None]
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, *self.tasks._finalizers, return_exceptions=True)
        await self.http.aclose()

    def crash(self, target, method: str, *, when: str = "before", nth: int = 1, where=lambda *a, **k: True,
              is_async: bool = False) -> None:
        """第 nth 次满足条件的 method 调用之前（或之后）让进程死掉。"""
        original = getattr(target, method)
        seen = {"n": 0}
        if is_async:
            async def wrapper(*args, **kwargs):
                if where(*args, **kwargs):
                    seen["n"] += 1
                    if seen["n"] == nth:
                        if when == "after":
                            await original(*args, **kwargs)
                        self.kill_now()
                        raise Killed
                return await original(*args, **kwargs)
        else:
            def wrapper(*args, **kwargs):
                if where(*args, **kwargs):
                    seen["n"] += 1
                    if seen["n"] == nth:
                        if when == "after":
                            original(*args, **kwargs)
                        self.kill_now()
                        raise Killed
                return original(*args, **kwargs)
        setattr(target, method, wrapper)

    async def die(self, task: Task) -> None:
        """等任务的 worker 因为 Killed 结束，然后收尾。"""
        worker = task._worker
        with contextlib.suppress(BaseException):
            await asyncio.wait_for(asyncio.shield(worker), 10)
        await self.kill_quiet()

    async def kill_quiet(self) -> None:
        with contextlib.suppress(Exception):
            await self.kill()

    async def stop(self) -> None:
        with contextlib.suppress(Exception):
            await self.tasks.shutdown()
        with contextlib.suppress(Exception):
            await self.saver.conn.close()
        with contextlib.suppress(Exception):
            await self.journal.aclose()
        with contextlib.suppress(Exception):
            await self.http.aclose()


@pytest.fixture
def state_db(eval_db):
    from app.journal_migrate import migrate

    with eval_db.scratch_db() as url:
        migrate(url)
        yield url


@pytest.fixture
async def rigs(state_db):
    made: list[Rig] = []
    debug_rigs[:] = made
    task_url_for_debug[:] = [state_db]

    async def make(model, java: Java | None = None, **kwargs) -> Rig:
        rig = Rig(state_db, model, java or Java(), **kwargs)
        made.append(rig)
        return await rig.start()

    yield make
    for rig in made:
        await rig.stop()


def rows(url: str, query: str, *args):
    with psycopg.connect(url) as conn:
        return conn.execute(query, args).fetchall()


def kinds(url: str, task_id: str) -> list[str]:
    return [r[0] for r in rows(url, "select kind from agent_runtime.turn_event where task_id=%s order by seq",
                               task_id)]


def event_payloads(url: str, task_id: str, kind: str) -> list[dict]:
    return [r[0] for r in rows(url, "select payload from agent_runtime.turn_event where task_id=%s and kind=%s "
                                    "order by seq", task_id, kind)]


def checkpoint_count(url: str, task_id: str) -> int:
    return rows(url, "select count(*) from agent_runtime.checkpoints where thread_id=%s", task_id)[0][0]


async def finished(task: Task, timeout: float = 15):
    try:
        await asyncio.wait_for(asyncio.shield(task._worker), timeout)
    except TimeoutError:
        stacks = []
        for pending in asyncio.all_tasks():
            if not pending.done():
                chain, coro = [], pending.get_coro()
                while coro is not None:
                    frame = getattr(coro, "cr_frame", None) or getattr(coro, "ag_frame", None) \
                        or getattr(coro, "gi_frame", None)
                    if frame is not None:
                        chain.append(f"{frame.f_code.co_name}:{frame.f_lineno}")
                    coro = getattr(coro, "cr_await", None) or getattr(coro, "ag_await", None) \
                        or getattr(coro, "gi_yieldfrom", None)
                stacks.append(f"{pending.get_name()}: " + " -> ".join(chain))
        import sys
        import traceback

        for thread_id, frame in sys._current_frames().items():
            stacks.append(f"线程 {thread_id}: " + " | ".join(
                f"{f.name}:{f.lineno}" for f in traceback.extract_stack(frame)[-5:]))
        for index, rig in enumerate(debug_rigs):
            with contextlib.suppress(Exception):
                pg = rig.saver.conn.pgconn
                stacks.append(f"rig{index}: saver.lock={rig.saver.lock.locked()} conn_closed={rig.saver.conn.closed} "
                              f"txn={pg.transaction_status} pipeline={pg.pipeline_status} dead={rig.dead}")
        with psycopg.connect(task_url_for_debug[0], autocommit=True) as conn:
            for row in conn.execute("select pid,state,wait_event_type,wait_event,xact_start is not null,"
                                    "left(query,120) from pg_stat_activity where datname=current_database() "
                                    "and pid<>pg_backend_pid()").fetchall():
                stacks.append(f"PG {row}")
        raise AssertionError(f"任务 {task.status} 没有在 {timeout}s 内结束；协程栈：\n" + "\n".join(stacks)) from None


async def reboot(rig: Rig, model, java: Java | None = None, **kwargs) -> tuple[Rig, TaskRegistry]:
    """用同一个库再起一个「进程」并拉起恢复。"""
    # 同一个事件循环里旧连接刚关、新连接马上拿到同一个 fd 号时，旧连接被取消的等待留下的 remove_reader
    # 回调可能晚到并摘掉新连接的监听（真实重启是新进程，没有这个问题），所以等几轮事件循环再起新的
    await asyncio.sleep(0.1)
    new = Rig(rig.url, model, java or rig.java, **{"budget_file": getattr(rig, "budget_file", None),
                                                    "quota": rig.quota, **kwargs})
    await new.start()
    debug_rigs.append(new)
    new.tasks.start_recovery()
    return new, new.tasks


# ---------------------------------------------------------------------------------------------------------
# 基础：checkpoint 随执行写入并被事件引用，终态后删除


async def test_checkpoints_are_referenced_by_events_and_deleted_at_terminal(rigs, state_db):
    rig = await rigs(ScriptedModel(reply("", ("get_positions", {})), reply("没有持仓")))
    task = await rig.submit()
    await finished(task)
    assert task.status == "completed"
    committed = event_payloads(state_db, task.id, "checkpoint_committed")
    assert len(committed) >= 3 and all(c["epoch"] == 1 for c in committed)
    # 引用的是产生这个 checkpoint 的那次调用（节点结束后才写 checkpoint，那时 attempt 上下文已经退出）
    opened_ids = {o["attempt_id"] for o in event_payloads(state_db, task.id, "attempt_open")}
    referenced = [c["attempt"] for c in committed]
    assert referenced[0] is None and referenced[-1] in opened_ids
    assert all(a is None or a in opened_ids for a in referenced)
    assert kinds(state_db, task.id).count("final") == 1
    # 终态即删 thread：checkpoint、blob、pending writes 都不留
    for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
        assert rows(state_db, f"select count(*) from agent_runtime.{table} where thread_id=%s", task.id)[0][0] == 0
    # 模型调用和工具调用都有成对的 attempt 事件
    opens = event_payloads(state_db, task.id, "attempt_open")
    closes = {c["attempt_id"] for c in event_payloads(state_db, task.id, "attempt_close")}
    assert [o["type"] for o in opens] == ["model", "tool", "model"]
    assert all(o["attempt_id"] in closes for o in opens)


async def test_grant_less_task_is_not_checkpointed(rigs, state_db):
    """/v1/chat 和没有任务授权的任务：运行器带着 saver，但这些任务没有 thread_id，必须正常完成而不是报错。"""
    rig = await rigs(ScriptedModel(reply("你好")))
    task, _ = await rig.tasks.create(rig.user(), "问候", None, internal=True)
    await finished(task)
    assert task.status == "completed" and task.answer == "你好"
    assert "checkpoint_committed" not in kinds(state_db, task.id)
    assert "attempt_open" not in kinds(state_db, task.id)


# ---------------------------------------------------------------------------------------------------------
# 故障窗口表


async def test_window_01_crash_before_create_commits_leaves_no_task(rigs, state_db):
    rig = await rigs(ScriptedModel(reply("好")))
    original = rig.journal.append

    def failing(task_id, kind, *args, **kwargs):
        if kind == "user.message":
            raise RuntimeError("创建事务在提交前失败")
        return original(task_id, kind, *args, **kwargs)

    rig.journal.append = failing
    with pytest.raises(RuntimeError):
        await rig.submit(idempotency_key="k1")
    assert rows(state_db, "select count(*) from agent_runtime.task_projection")[0][0] == 0
    # 孤儿授权已撤销；客户端用同一个 Idempotency-Key 重试，任务只创建一次
    assert all(g["revoked"] for g in rig.java.grant.grants.values())
    rig.journal.append = original
    task = await rig.submit(idempotency_key="k1")
    await finished(task)
    assert task.status == "completed"
    assert rows(state_db, "select count(*) from agent_runtime.task_projection")[0][0] == 1


async def test_window_02_created_but_not_started_restarts_from_scratch(rigs, state_db):
    rig = await rigs(ScriptedModel())
    rig.crash(rig.journal, "append", where=lambda task_id, kind, *a, **k: kind == "task.started")
    task = await rig.submit()
    await rig.die(task)
    assert checkpoint_count(state_db, task.id) == 0
    assert rows(state_db, "select status from agent_runtime.task_projection")[0][0] == "queued"

    model = ScriptedModel(reply("从头开始的回答"))
    new, tasks = await reboot(rig, model)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed" and restored.answer == "从头开始的回答"
    assert len(model.calls) == 1
    recovered = event_payloads(state_db, task.id, "task_recovered")
    assert recovered[0]["from_checkpoint_id"] is None and recovered[0]["recover_count"] == 1
    assert kinds(state_db, task.id).count("final") == 1


async def test_window_03_open_model_attempt_is_charged_at_reserved_limit(rigs, state_db, tmp_path):
    budget_file = tmp_path / "budget.json"
    rig = await rigs(ScriptedModel(HANG), budget_file=budget_file)
    rig.budget_file = budget_file
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    opened = event_payloads(state_db, task.id, "attempt_open")
    assert opened and opened[0]["type"] == "model" and opened[0]["reserved_tokens"] == 4096
    assert not event_payloads(state_db, task.id, "attempt_close")
    await rig.kill()

    model = ScriptedModel(reply("重新调用的回答", input_tokens=50, output_tokens=10))
    new, tasks = await reboot(rig, model, budget_file=budget_file)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed" and len(model.calls) == 1
    closes = event_payloads(state_db, task.id, "attempt_close")
    voided = [c for c in closes if c.get("error") == "voided_on_recovery"]
    assert voided and voided[0]["usage"]["outputTokens"] == 4096
    # 月预算：作废的 attempt 按预留上限计入，加上重新调用的实际用量；用量计入任务预算
    expected = Prices(Decimal(2), Decimal("0.04"), Decimal(8)).cost(ModelUsage(50, 4096 + 10))
    assert Decimal(str(new.budget.snapshot()["monthSpent"])) == pytest.approx(expected, rel=Decimal("0.0001"))
    assert restored.usage["outputTokens"] == 4096 + 10


async def test_window_04_partial_answer_is_reset_and_regenerated_from_checkpoint(rigs, state_db):
    rig = await rigs(ScriptedModel(("partial", "重启前推送的半截回答")))
    task = await rig.submit()
    for _ in range(200):
        if any(e.get("text") for e in [{}] + [t for t in task.events if t["type"] == "delta"]):
            break
        await asyncio.sleep(0.02)
    assert task.answer == "重启前推送的半截回答"
    await rig.kill()

    new, tasks = await reboot(rig, ScriptedModel(reply("重新生成的完整回答")))
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.answer == "重新生成的完整回答"
    wire = tasks.replay(restored, 0)
    types = [e["type"] for e in wire]
    assert types.index("recovered") < types.index("answer_reset") < types.index("done")
    # 部分回答不持久：重启前的 delta 已经推给客户端，恢复后以 answer_reset 作废，done 里的最终答案是权威
    assert wire[-1]["answer"] == "重新生成的完整回答"
    # 客户端按事件游标重连：只补发游标之后的事件，seq 连续
    seqs = [e["seq"] for e in wire]
    assert seqs == sorted(set(seqs))
    cursor = next(e["seq"] for e in wire if e["type"] == "recovered") - 1
    assert [e["type"] for e in tasks.replay(restored, cursor)][0] == "recovered"


async def test_window_05_open_read_tool_attempt_is_requeried(rigs, state_db):
    java = Java()
    java.hang_business = True
    rig = await rigs(ScriptedModel(reply("", ("get_positions", {}))), java)
    task = await rig.submit()
    for _ in range(200):
        if java.business_calls:
            break
        await asyncio.sleep(0.02)
    assert [o["type"] for o in event_payloads(state_db, task.id, "attempt_open")] == ["model", "tool"]
    await rig.kill()

    java.hang_business = False
    java.business_calls = 0
    model = ScriptedModel(reply("没有持仓"))
    new, tasks = await reboot(rig, model, java)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed" and java.business_calls == 1  # 读工具幂等，新 attempt 重查
    assert restored.answer == "没有持仓"


async def test_window_06_tool_result_without_checkpoint_requeries_from_previous_checkpoint(rigs, state_db):
    java = Java()
    rig = await rigs(ScriptedModel(reply("", ("get_positions", {}))), java)
    # put 依次是：输入、第 0 步、模型节点之后、工具节点之后……第 4 次是工具节点之后的 checkpoint：
    # 工具结果已经拿到，checkpoint 没写
    rig.crash(rig.saver, "aput", nth=4, is_async=True)
    task = await rig.submit()
    await rig.die(task)
    assert java.business_calls == 1 and event_payloads(state_db, task.id, "tool.result")
    assert len(event_payloads(state_db, task.id, "checkpoint_committed")) == 3

    java.business_calls = 0
    new, tasks = await reboot(rig, ScriptedModel(reply("没有持仓")), java)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed" and java.business_calls == 1  # 数据反正要重查


async def test_window_06b_stale_business_results_are_replaced_by_expired_placeholder(rigs, state_db):
    java = Java()
    model1 = ScriptedModel(reply("", ("get_positions", {})), reply("", ("get_positions", {})))
    rig = await rigs(model1, java)
    # 第 6 次 put 是第二轮工具节点之后的：第一轮的工具结果已经在更早的 checkpoint 里
    rig.crash(rig.saver, "aput", nth=6, is_async=True)
    task = await rig.submit()
    await rig.die(task)

    model = ScriptedModel(reply("重新查询后的回答"))
    new, tasks = await reboot(rig, model, java)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed"
    messages = model.calls[0][0]
    tool_messages = [m["content"] for m in messages if m["role"] == "tool"]
    # 重启前取得的第一轮结果换成了占位；第二轮的工具调用在恢复后重新执行，用的是新数据
    assert tool_messages[0] == EXPIRED_RESULT and len(tool_messages) == 2 and tool_messages[1] != EXPIRED_RESULT
    assert java.business_calls == 3
    assert any(m["role"] == "system" and m["content"] == RECOVERY_NOTICE for m in messages)
    # 恢复后额外的工具调用次数与原上限等量：恢复时已有 1 次调用，这次仍然提供工具
    assert model.calls[0][1] is not None


async def test_window_07_checkpoint_without_committed_event_is_ignored(rigs, state_db):
    rig = await rigs(ScriptedModel(reply("", ("get_positions", {}))))
    # 第 2 个 checkpoint 写进了 saver，但 checkpoint_committed 没写就死了
    rig.crash(rig.journal, "checkpoint_committed", nth=2)
    task = await rig.submit()
    await rig.die(task)
    referenced = [c["checkpoint_id"] for c in event_payloads(state_db, task.id, "checkpoint_committed")]
    stored = [r[0] for r in rows(state_db, "select checkpoint_id from agent_runtime.checkpoints where thread_id=%s "
                                          "order by checkpoint_id", task.id)]
    assert len(stored) == 2 and len(referenced) == 1 and stored[-1] not in referenced

    new, tasks = await reboot(rig, ScriptedModel(reply("续上了")))
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed"
    # 退回上一个被引用的 checkpoint，没有用 saver 里更新的那个
    assert event_payloads(state_db, task.id, "task_recovered")[0]["from_checkpoint_id"] == referenced[0]


async def test_window_08_valid_checkpoint_continues_from_that_point(rigs, state_db):
    model1 = ScriptedModel(reply("", ("get_positions", {})), HANG)
    java = Java()
    rig = await rigs(model1, java)
    task = await rig.submit()
    for _ in range(300):
        if len(model1.calls) == 2:
            break
        await asyncio.sleep(0.02)
    latest = event_payloads(state_db, task.id, "checkpoint_committed")[-1]["checkpoint_id"]
    await rig.kill()

    model = ScriptedModel(reply("第二步的回答"))
    new, tasks = await reboot(rig, model, java)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed" and restored.answer == "第二步的回答"
    assert event_payloads(state_db, task.id, "task_recovered")[0]["from_checkpoint_id"] == latest
    assert len(model.calls) == 1 and java.business_calls == 1  # 第一步的工具调用没有重做


async def test_window_08b_polluted_latest_is_not_used(rigs, state_db):
    model1 = ScriptedModel(reply("", ("get_positions", {})), HANG)
    rig = await rigs(model1)
    task = await rig.submit()
    for _ in range(300):
        if len(model1.calls) == 2:
            break
        await asyncio.sleep(0.02)
    referenced = event_payloads(state_db, task.id, "checkpoint_committed")[-1]["checkpoint_id"]
    # 旧 epoch 的迟到写入：一个更新的、没有被引用的 checkpoint 成了 thread 的 latest
    from langgraph.checkpoint.base import empty_checkpoint

    polluter = await open_saver(state_db)
    await polluter.aput({"configurable": {"thread_id": task.id, "checkpoint_ns": ""}}, empty_checkpoint(),
                        {"source": "loop", "step": 99, "parents": {}}, {})
    await polluter.conn.close()
    latest = await rig.saver.aget_tuple({"configurable": {"thread_id": task.id, "checkpoint_ns": ""}})
    assert latest.checkpoint["id"] != referenced
    await rig.kill()

    new, tasks = await reboot(rig, ScriptedModel(reply("按被引用的 checkpoint 恢复")))
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed" and restored.answer == "按被引用的 checkpoint 恢复"
    assert event_payloads(state_db, task.id, "task_recovered")[0]["from_checkpoint_id"] == referenced


async def test_window_09_final_generated_without_final_event_is_regenerated_once(rigs, state_db):
    rig = await rigs(ScriptedModel(reply("第一次生成的最终回答")))
    rig.crash(rig.journal, "append_final", where=lambda task_id, event, **k: event["type"] == "done")
    task = await rig.submit()
    await rig.die(task)
    assert "final" not in kinds(state_db, task.id)
    # 重启前 turn.completed 已经写了：重新生成的任务看不到它自己上一次的回答
    assert "turn.completed" in kinds(state_db, task.id)

    model = ScriptedModel(reply("重新生成的最终回答"))
    new, tasks = await reboot(rig, model)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed" and restored.answer == "重新生成的最终回答"
    assert kinds(state_db, task.id).count("final") == 1
    assert [e["answer"] for e in event_payloads(state_db, task.id, "final")] == ["重新生成的最终回答"]
    # 会话历史里只有一份：重新生成覆盖了上一次的 turn.completed
    assert [e["answer"] for e in event_payloads(state_db, task.id, "turn.completed")] == ["重新生成的最终回答"]
    assert [m.content for m in new.journal.history(1001, restored.conversation_id)][0] == "查持仓"
    # 唯一约束：再追加一条 final 被拒绝（返回 False，不是异常）
    assert new.journal.append_final(task.id, {"type": "done", "answer": "第二条"}, source="assistant",
                                    snapshot=restored.snapshot()) is False
    assert kinds(state_db, task.id).count("final") == 1


async def test_window_10_final_persisted_but_row_not_terminal_only_finishes_and_revokes(rigs, state_db):
    rig = await rigs(ScriptedModel(reply("已经落库的最终回答")))
    rig.crash(rig.journal, "append", where=lambda task_id, kind, *a, **k: kind == "task.finished")
    task = await rig.submit()
    await rig.die(task)
    assert kinds(state_db, task.id).count("final") == 1
    assert rows(state_db, "select status from agent_runtime.task_projection")[0][0] == "running"
    grant_id = next(iter(rig.java.grant.grants))
    assert not rig.java.grant.grants[grant_id]["revoked"]
    renewed_before = rig.java.grant.renewed

    model = ScriptedModel()  # 脚本为空：再调模型就会抛 IndexError
    new, tasks = await reboot(rig, model)
    restored = tasks._tasks[task.id]
    assert restored.status == "completed" and restored.answer == "已经落库的最终回答"
    await asyncio.gather(*tasks._finalizers)
    assert model.calls == [] and rig.java.grant.renewed == renewed_before  # 短路：不续签、不调模型
    assert rig.java.grant.grants[grant_id]["revoked"]
    assert kinds(state_db, task.id).count("final") == 1
    assert checkpoint_count(state_db, task.id) == 0


async def test_window_11_write_in_doubt_is_never_replayed(rigs, state_db):
    model1 = ScriptedModel(HANG)
    rig = await rigs(model1)
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    # 合成的写工具请求：有请求事件，没有结果事件（真实的写工具留到 P4）
    rig.journal.append(task.id, "tool_write_requested", {"name": "place_order", "call_id": "w1"}, source="business")
    await rig.kill()

    model = ScriptedModel(reply("不应该被调用"))
    new, tasks = await reboot(rig, model)
    restored = tasks._tasks[task.id]
    assert restored.status == "interrupted" and restored.reason == "write_in_doubt"
    assert model.calls == [] and rig.java.business_calls == 0
    assert tasks.replay(restored, 0)[-1] == {"seq": restored.last_event_seq, "type": "error", "code": "interrupted",
                                             "reason": "write_in_doubt"}
    assert [w["call_id"] for w in new.journal.recovery_view(task.id)["write_in_doubt"]] == ["w1"]
    # 有结果事件的写调用不算未决
    new.journal.append(task.id, "tool_write_result", {"call_id": "w1", "ok": True}, source="business")
    assert new.journal.recovery_view(task.id)["write_in_doubt"] == []


async def test_window_12_cancel_while_down_takes_effect_at_startup(rigs, state_db):
    rig = await rigs(ScriptedModel(HANG))
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    await rig.kill()
    # 停机期间收到的取消：只有持久化的标志（由 API 进程写）
    with psycopg.connect(state_db, autocommit=True) as conn:
        conn.execute("update agent_runtime.task_projection set cancel_requested=true where task_id=%s", (task.id,))

    model = ScriptedModel(reply("不应该被调用"))
    new, tasks = await reboot(rig, model)
    restored = tasks._tasks[task.id]
    assert restored.status == "cancelled" and model.calls == []
    assert tasks.replay(restored, 0)[-1]["code"] == "cancelled"


async def test_window_12b_cancel_request_is_persisted(rigs, state_db):
    rig = await rigs(ScriptedModel(HANG))
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    await rig.tasks.cancel(1001, task.id)
    await finished(task) if task._worker else None
    assert rows(state_db, "select cancel_requested from agent_runtime.task_projection")[0][0] is True


async def test_window_13_stale_epoch_writes_fail_and_old_process_stops(rigs, state_db):
    model1 = ScriptedModel(("partial", "旧进程的半截回答"))
    rig = await rigs(model1)
    task = await rig.submit()
    for _ in range(200):
        if task.answer:
            break
        await asyncio.sleep(0.02)
    # 新实例取得租约时 epoch +1；这里直接模拟：旧进程还在，但行上的 epoch 已经变了
    with psycopg.connect(state_db, autocommit=True) as conn:
        conn.execute("update agent_runtime.task_projection set epoch=epoch+1 where task_id=%s", (task.id,))
    with pytest.raises(EpochLost):
        rig.journal.append(task.id, "stream.event", {"seq": 99, "type": "delta", "text": "x"}, source="assistant")
    with pytest.raises(EpochLost):
        rig.journal.checkpoint_committed(task.id, "bogus")
    with pytest.raises(EpochLost):
        rig.journal.append_final(task.id, {"type": "done", "answer": "x"}, source="assistant",
                                 snapshot=task.snapshot())
    assert "final" not in kinds(state_db, task.id)
    assert "bogus" not in json.dumps(event_payloads(state_db, task.id, "checkpoint_committed"))
    # 旧进程的 worker 在下一次写入时发现自己过期，直接退出：不写终态、不撤销授权
    task._worker.cancel()
    await asyncio.gather(task._worker, return_exceptions=True)
    assert task.status != "completed"


async def test_window_13b_old_worker_exits_on_its_next_write(rigs, state_db):
    gate = asyncio.Event()

    class GatedModel(ScriptedModel):
        async def stream(self, messages, tools, max_tokens):
            await gate.wait()
            async for event in super().stream(messages, tools, max_tokens):
                yield event

    rig = await rigs(GatedModel(reply("旧进程的回答")))
    task = await rig.submit()
    for _ in range(200):
        if len(event_payloads(state_db, task.id, "checkpoint_committed")) >= 1:
            break
        await asyncio.sleep(0.02)
    with psycopg.connect(state_db, autocommit=True) as conn:
        conn.execute("update agent_runtime.task_projection set epoch=epoch+1 where task_id=%s", (task.id,))
    gate.set()
    await finished(task)
    assert task.status != "completed"
    assert "final" not in kinds(state_db, task.id)
    assert rows(state_db, "select status from agent_runtime.task_projection")[0][0] == "running"
    assert not any(g["revoked"] for g in rig.java.grant.grants.values())


async def test_window_14_revoked_grant_fails_with_auth_expired(rigs, state_db):
    rig = await rigs(ScriptedModel(HANG))
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    await rig.kill()
    grant_id = next(iter(rig.java.grant.grants))
    rig.java.grant.grants[grant_id]["revoked"] = True

    model = ScriptedModel(reply("不应该被调用"))
    new, tasks = await reboot(rig, model)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "failed" and restored.error_code == "auth_expired" and model.calls == []
    assert tasks.replay(restored, 0)[-1]["code"] == "auth_expired"


async def test_window_14b_java_unavailable_is_retried_then_interrupted_not_failed(rigs, state_db):
    rig = await rigs(ScriptedModel(HANG))
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    await rig.kill()
    rig.java.grant.renew_status = 503

    new, tasks = await reboot(rig, ScriptedModel(reply("不应该被调用")), recovery_auth_retry_s=0.2)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "interrupted" and restored.reason == "auth_unavailable"


async def test_window_14c_java_recovering_during_retry_resumes_the_task(rigs, state_db):
    rig = await rigs(ScriptedModel(HANG))
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    await rig.kill()
    rig.java.grant.renew_status = 503
    new, tasks = await reboot(rig, ScriptedModel(reply("Java 恢复后接着做")), recovery_auth_retry_s=5)
    await asyncio.sleep(0.1)
    rig.java.grant.renew_status = None
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed" and restored.answer == "Java 恢复后接着做"


async def test_window_15_monthly_budget_is_reconciled_from_usage_events(rigs, state_db, tmp_path):
    budget_file = tmp_path / "budget.json"
    rig = await rigs(ScriptedModel(reply("回答", input_tokens=1000, output_tokens=500)), budget_file=budget_file)
    rig.budget_file = budget_file
    # attempt_close（含用量）已落库，月预算文件还没记就死了
    rig.crash(rig.runner.model, "settle")
    task = await rig.submit()
    await rig.die(task)
    spent = json.loads(budget_file.read_text())
    assert Decimal(spent["month_spent"]) == 0
    usage_events = [c for c in event_payloads(state_db, task.id, "attempt_close") if "usage" in c]
    assert usage_events

    new, tasks = await reboot(rig, ScriptedModel(reply("回答", input_tokens=1000, output_tokens=500)),
                              budget_file=budget_file)
    expected = Prices(Decimal(2), Decimal("0.04"), Decimal(8)).cost(ModelUsage(1000, 500))
    after_startup = Decimal(json.loads(budget_file.read_text())["month_spent"])
    # 启动对账补记了落库的用量；之后恢复任务重新生成时又按实际用量记一次
    assert after_startup == expected
    await finished(tasks._tasks[task.id])
    # 再对账一次不会重复记
    assert new.tasks.reconcile_budget() == 0


async def test_attempts_are_sent_to_java_in_header(rigs, state_db):
    seen = []

    class Spy(Java):
        def _business(self, request):
            seen.append(request.headers.get("x-agent-attempt"))
            return super()._business(request)

    rig = await rigs(ScriptedModel(reply("", ("get_positions", {})), reply("好")), Spy())
    task = await rig.submit()
    await finished(task)
    tool_attempts = [o["attempt_id"] for o in event_payloads(state_db, task.id, "attempt_open")
                     if o["type"] == "tool"]
    assert seen == tool_attempts


# ---------------------------------------------------------------------------------------------------------
# 判定顺序：不满足条件时按原因结束


def make_active_task(rig: Rig, **overrides) -> Task:
    """直接在库里放一个带授权的未终态任务（模拟上个进程留下的）。"""
    task = Task(uuid.uuid4().hex, 1001, uuid.uuid4().hex, "长任务", status="running", _user=rig.user(),
                _grant_id="00000000-0000-4000-8000-0000000000aa", _grant_not_after=time.time() + 3000,
                _fingerprint=rig.runner.fingerprint, _deadline_at=None)
    for key, value in overrides.items():
        setattr(task, key, value)
    rig.journal.create(task, None, 5)
    return task


@pytest.mark.parametrize(("change", "status", "reason", "code"), [
    ({"_fingerprint": "旧提示词:abc:fake-model"}, "interrupted", "version_mismatch", "interrupted"),
    ({"_grant_id": None}, "interrupted", "no_grant", "interrupted"),
    ({"_deadline_at": time.time() - 5}, "interrupted", "deadline_passed", "interrupted"),
    ({"_grant_not_after": time.time() - 5}, "failed", None, "auth_expired"),
])
async def test_conditions_decide_the_terminal_state_and_reason(rigs, state_db, change, status, reason, code):
    rig = await rigs(ScriptedModel())
    task = make_active_task(rig, **change)
    await rig.kill_quiet()
    model = ScriptedModel(reply("不应该被调用"))
    new, tasks = await reboot(rig, model)
    restored = tasks._tasks[task.id]
    assert (restored.status, restored.reason, restored.error_code) == (status, reason, code)
    assert model.calls == []


async def test_task_older_than_snapshot_retention_is_not_recovered(rigs, state_db):
    rig = await rigs(ScriptedModel())
    task = make_active_task(rig)
    with psycopg.connect(state_db, autocommit=True) as conn:
        conn.execute("update agent_runtime.task_projection set created_at=now()-interval '25 hours' where task_id=%s",
                     (task.id,))
    await rig.kill_quiet()
    new, tasks = await reboot(rig, ScriptedModel())
    restored = tasks._tasks[task.id]
    assert (restored.status, restored.reason) == ("interrupted", "expired")


async def test_recover_count_limit_stops_crash_loops(rigs, state_db):
    rig = await rigs(ScriptedModel(HANG))
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    for attempt in range(2):
        await rig.kill_quiet() if attempt == 0 else None
        model = ScriptedModel(HANG)
        rig, tasks = await reboot(rig, model)
        for _ in range(300):
            if model.calls:
                break
            await asyncio.sleep(0.02)
        assert tasks._tasks[task.id].status == "running"
        await rig.kill()
    assert rows(state_db, "select recover_count from agent_runtime.task_projection")[0][0] == 2
    model = ScriptedModel(reply("不应该被调用"))
    new, tasks = await reboot(rig, model)
    restored = tasks._tasks[task.id]
    assert (restored.status, restored.reason) == ("interrupted", "recover_limit") and model.calls == []


async def test_unusable_checkpoint_interrupts_instead_of_widening_allowlist(rigs, state_db):
    model1 = ScriptedModel(reply("", ("get_positions", {})), HANG)
    rig = await rigs(model1)
    task = await rig.submit()
    for _ in range(300):
        if len(model1.calls) == 2:
            break
        await asyncio.sleep(0.02)
    await rig.kill()
    # 把所有被引用的 checkpoint 换成含有允许列表之外类型的内容
    from dataclasses import dataclass

    from langgraph.checkpoint.base import empty_checkpoint

    @dataclass
    class Intruder:
        value: int

    saver = await open_saver(state_db)
    ids = [c["checkpoint_id"] for c in event_payloads(state_db, task.id, "checkpoint_committed")]
    with psycopg.connect(state_db, autocommit=True) as conn:
        conn.execute("delete from agent_runtime.checkpoints where thread_id=%s", (task.id,))
        conn.execute("delete from agent_runtime.checkpoint_blobs where thread_id=%s", (task.id,))
    checkpoint = empty_checkpoint()
    checkpoint["id"] = ids[-1]
    checkpoint["channel_values"] = {"usage": Intruder(1)}
    checkpoint["channel_versions"] = {"usage": "1"}
    # 写入时不拦（序列化器只管读）；恢复读出来时必须被拒绝
    await saver.aput({"configurable": {"thread_id": task.id, "checkpoint_ns": ""}}, checkpoint,
                     {"source": "loop", "step": 1, "parents": {}}, {"usage": "1"})
    await saver.conn.close()

    model = ScriptedModel(reply("不应该被调用"))
    new, tasks = await reboot(rig, model)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert (restored.status, restored.reason) == ("interrupted", "checkpoint_unusable") and model.calls == []


async def test_graceful_shutdown_keeps_task_running_and_restart_recovers_it(rigs, state_db):
    model1 = ScriptedModel(reply("", ("get_positions", {})), HANG)
    rig = await rigs(model1)
    task = await rig.submit()
    for _ in range(300):
        if len(model1.calls) == 2:
            break
        await asyncio.sleep(0.02)
    queue = rig.tasks.subscribe(task)
    await rig.tasks.shutdown()
    # 订阅者收到结束哨兵（客户端按事件游标重连），任务没有被写成 interrupted，授权也没有撤销
    assert (await asyncio.wait_for(queue.get(), 2)) is None
    assert rows(state_db, "select status from agent_runtime.task_projection")[0][0] == "running"
    assert not any(g["revoked"] for g in rig.java.grant.grants.values())
    assert checkpoint_count(state_db, task.id) >= 2
    await rig.saver.conn.close()
    await rig.journal.aclose()

    new, tasks = await reboot(rig, ScriptedModel(reply("重启后完成")))
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed" and restored.answer == "重启后完成"
    await asyncio.gather(*tasks._finalizers)
    assert all(g["revoked"] for g in rig.java.grant.grants.values())
    assert kinds(state_db, task.id).count("final") == 1


async def test_user_cancel_during_run_is_not_recovered_after_shutdown(rigs, state_db):
    rig = await rigs(ScriptedModel(HANG))
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    await rig.tasks.cancel(1001, task.id)
    await finished(task) if task._worker else None
    assert task.status == "cancelled"
    assert checkpoint_count(state_db, task.id) == 0
    await asyncio.gather(*rig.tasks._finalizers)
    assert all(g["revoked"] for g in rig.java.grant.grants.values())


async def test_http_events_after_restart_deliver_recovered_stream(rigs, state_db):
    """客户端按现有事件游标重连：先 snapshot，再补发游标之后的事件（含 recovered、answer_reset、done）。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.task_api import router

    model1 = ScriptedModel(("partial", "半截"))
    rig = await rigs(model1)
    task = await rig.submit()
    for _ in range(200):
        if task.answer:
            break
        await asyncio.sleep(0.02)
    cursor = task.last_event_seq
    await rig.kill()
    new, tasks = await reboot(rig, ScriptedModel(reply("恢复后的回答")))
    await finished(tasks._tasks[task.id])

    app = FastAPI()
    app.include_router(router)
    app.state.tasks = tasks
    app.state.settings = type("S", (), {"heartbeat_s": 5.0, "delegation_public_key": None})()
    from app.auth import current_user

    app.dependency_overrides[current_user] = lambda: new.user()
    app.state.metrics = __import__("app.metrics", fromlist=["noop_metrics"]).noop_metrics()
    with TestClient(app) as client:
        body = await asyncio.to_thread(lambda: client.get(f"/v1/tasks/{task.id}/events",
                                                           headers={"Last-Event-ID": str(cursor)}).text)
    names = [line.removeprefix("event: ") for line in body.splitlines() if line.startswith("event: ")]
    assert names[0] == "snapshot" and names.index("recovered") < names.index("answer_reset") < names.index("done")


async def test_tool_call_allowance_is_renewed_but_token_budget_is_not(rigs, state_db):
    """恢复后允许再调与原上限等量的工具；总 token 预算不放宽：重启前的用量和未结算 attempt 的预留上限都计入。"""
    limits = TurnLimits(max_tool_calls=1, max_output_tokens=4096, max_task_output_tokens=None, max_total_tokens=20000)
    java = Java()
    model1 = ScriptedModel(reply("", ("get_positions", {}), input_tokens=1000, output_tokens=100), HANG)
    rig = await rigs(model1, java, limits=limits)
    task = await rig.submit()
    for _ in range(300):
        if len(model1.calls) >= 2:
            break
        await asyncio.sleep(0.02)
    assert model1.calls[1][1] is None  # 工具额度（1 次）已经用完，重启前不再提供工具
    await rig.kill()

    model = ScriptedModel(reply("", ("get_positions", {}), input_tokens=100, output_tokens=10),
                          reply("最终回答", input_tokens=100, output_tokens=10))
    new, tasks = await reboot(rig, model, java, limits=limits)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert restored.status == "completed" and restored.answer == "最终回答"
    assert model.calls[0][1] is not None  # 恢复后又提供了工具，并且这次调用确实被执行了
    assert java.business_calls == 2
    used = restored.usage["inputTokens"] + restored.usage["outputTokens"]
    assert used == 1000 + 100 + 4096 + 110 + 110  # 重启前的用量 + 未结算 attempt 的预留上限 + 恢复后的实际用量


async def test_small_total_budget_is_exhausted_by_an_unsettled_attempt(rigs, state_db):
    limits = TurnLimits(max_tool_calls=4, max_output_tokens=4096, max_task_output_tokens=None, max_total_tokens=3000)
    model1 = ScriptedModel(HANG)
    rig = await rigs(model1, limits=limits)
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    await rig.kill()
    model = ScriptedModel(reply("不应该被调用"))
    new, tasks = await reboot(rig, model, limits=limits)
    restored = tasks._tasks[task.id]
    await finished(restored)
    # 预留上限是 3000（剩余预算），计入后总预算用尽：宁可多记，不放宽
    assert restored.status == "failed" and restored.error_code == "task_budget_exhausted" and model.calls == []


async def test_final_error_interrupted_short_circuit_keeps_interrupted_and_reason(rigs, state_db):
    """final 已落库（error interrupted）、任务行还是 running：启动短路补写终态时不能变成 failed，原因码保留。"""
    rig = await rigs(ScriptedModel())
    task = make_active_task(rig)
    rig.journal.append_final(task.id, {"seq": 2, "type": "error", "code": "interrupted", "reason": "write_in_doubt"},
                             source="system", snapshot=task.snapshot())
    await rig.kill_quiet()
    new, tasks = await reboot(rig, ScriptedModel())
    restored = tasks._tasks[task.id]
    assert (restored.status, restored.error_code, restored.reason) == ("interrupted", "interrupted", "write_in_doubt")


async def test_epoch_lost_while_finishing_does_not_revoke_the_grant_the_new_instance_uses(rigs, state_db):
    rig = await rigs(ScriptedModel(reply("回答")))
    original = rig.journal.append

    def lose_epoch_before_finish(task_id, kind, *args, **kwargs):
        if kind == "task.finished":
            with psycopg.connect(state_db, autocommit=True) as conn:
                conn.execute("update agent_runtime.task_projection set epoch=epoch+1 where task_id=%s", (task_id,))
        return original(task_id, kind, *args, **kwargs)

    rig.journal.append = lose_epoch_before_finish
    task = await rig.submit()
    await finished(task)
    await asyncio.gather(*rig.tasks._finalizers)
    # done/final 已经写下，task.finished 因为 epoch 被取走而失败：旧进程不通知、不撤销授权，行仍是 running
    assert kinds(state_db, task.id).count("final") == 1
    assert rows(state_db, "select status from agent_runtime.task_projection")[0][0] == "running"
    assert not any(g["revoked"] for g in rig.java.grant.grants.values())


async def test_unrecoverable_task_still_settles_its_open_model_attempt(rigs, state_db, tmp_path):
    """不能恢复的任务（这里是版本指纹不一致）里已经发出的模型调用也要按预留上限计入月预算，不能永远漏记。"""
    budget_file = tmp_path / "budget.json"
    rig = await rigs(ScriptedModel(HANG), budget_file=budget_file)
    rig.budget_file = budget_file
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    await rig.kill()
    with psycopg.connect(state_db, autocommit=True) as conn:
        conn.execute("update agent_runtime.task_projection set fingerprint='旧版本' where task_id=%s", (task.id,))

    model = ScriptedModel(reply("不应该被调用"))
    new, tasks = await reboot(rig, model, budget_file=budget_file)
    restored = tasks._tasks[task.id]
    assert (restored.status, restored.reason) == ("interrupted", "version_mismatch") and model.calls == []
    expected = Prices(Decimal(2), Decimal("0.04"), Decimal(8)).cost(ModelUsage(0, 4096))
    assert Decimal(str(new.budget.snapshot()["monthSpent"])) == pytest.approx(expected, rel=Decimal("0.0001"))
    assert any(c.get("error") == "voided_on_recovery" for c in event_payloads(state_db, task.id, "attempt_close"))


async def test_write_completed_after_the_chosen_checkpoint_is_not_replayed(rigs, state_db):
    """写工具的请求和结果都已落库，但落在所选 checkpoint 之后：从那个 checkpoint 恢复会再执行一遍，一律按写入未决。"""
    model1 = ScriptedModel(reply("", ("get_positions", {})), HANG)
    rig = await rigs(model1)
    task = await rig.submit()
    for _ in range(300):
        if len(model1.calls) == 2:
            break
        await asyncio.sleep(0.02)
    # 合成：最后一个 checkpoint 之后，一次写调用已经有请求也有结果（真实的写工具留到 P4）
    rig.journal.append(task.id, "tool_write_requested", {"name": "place_order", "call_id": "w2"}, source="business")
    rig.journal.append(task.id, "tool_write_result", {"call_id": "w2", "ok": True}, source="business")
    await rig.kill()
    model = ScriptedModel(reply("不应该被调用"))
    new, tasks = await reboot(rig, model)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert (restored.status, restored.reason) == ("interrupted", "write_in_doubt") and model.calls == []


async def test_duplicate_terminal_event_is_neither_broadcast_nor_numbered(rigs, state_db):
    rig = await rigs(ScriptedModel(HANG))
    task = await rig.submit()
    for _ in range(200):
        if event_payloads(state_db, task.id, "attempt_open"):
            break
        await asyncio.sleep(0.02)
    queue = rig.tasks.subscribe(task)
    assert rig.journal.append_final(task.id, {"seq": 900, "type": "done", "answer": "先到的"}, source="assistant",
                                    snapshot=task.snapshot())
    before = task.last_event_seq
    await rig.tasks._aappend_event(task, {"type": "error", "code": "internal"})
    assert task.last_event_seq == before and queue.empty()
    assert kinds(state_db, task.id).count("final") == 1
    assert [e["answer"] for e in event_payloads(state_db, task.id, "final")] == ["先到的"]


# ---------------------------------------------------------------------------------------------------------
# F3：持久用户日额度（usage_daily）。预留在模型调用前、结算在调用后；未结算的调用按预留上限计入，重启后不清零、不重复计


QUOTA = (200_000, 1_000_000)
TODAY = lambda: datetime.now(TZ).date()  # noqa: E731


def used_today(url: str, user_id: int = 1001) -> tuple[int, int]:
    """(已结算, 已预留)：直接读库，不经过 Agent。"""
    found = rows(url, "select tokens, reserved_tokens from agent_runtime.usage_daily where user_id=%s and day=%s",
                 user_id, TODAY())
    return found[0] if found else (0, 0)


async def wait_attempt(url: str, task: Task) -> None:
    for _ in range(200):
        if event_payloads(url, task.id, "attempt_open"):
            return
        await asyncio.sleep(0.02)
    raise AssertionError("模型调用没有发起")


async def test_quota_is_reserved_before_the_call_and_settled_with_actual_usage(rigs, state_db):
    model = ScriptedModel(HANG)
    rig = await rigs(model, quota=QUOTA)
    task = await rig.submit()
    await wait_attempt(state_db, task)
    # 调用进行中：预留的单次响应上限已经计入准入读数，还没有已结算用量
    assert used_today(state_db) == (0, 4096)
    assert await rig.runner.budget.used(1001) == 4096
    await rig.kill()

    new, tasks = await reboot(rig, ScriptedModel(reply("好的", input_tokens=50, output_tokens=10)))
    await finished(tasks._tasks[task.id])
    # 重启前未结算的调用按预留上限计入一次（4096），重新调用的实际用量（60）结算一次；不重复、没有残留预留
    assert used_today(state_db) == (4096 + 60, 0)
    assert tasks._tasks[task.id].usage["outputTokens"] == 4096 + 10


async def test_settled_usage_survives_a_restart(rigs, state_db):
    rig = await rigs(ScriptedModel(reply("你好", input_tokens=100, output_tokens=20)), quota=QUOTA)
    task = await rig.submit()
    await finished(task)
    assert used_today(state_db) == (120, 0)
    await rig.stop()
    new, _ = await reboot(rig, ScriptedModel())
    assert await new.runner.budget.used(1001) == 120  # 重启后不清零
    assert used_today(state_db) == (120, 0)


async def test_unrecoverable_task_open_attempt_is_counted_once_in_the_daily_quota(rigs, state_db):
    rig = await rigs(ScriptedModel(HANG), quota=QUOTA)
    task = await rig.submit()
    await wait_attempt(state_db, task)
    await rig.kill()
    with psycopg.connect(state_db, autocommit=True) as conn:
        conn.execute("update agent_runtime.task_projection set fingerprint='旧版本' where task_id=%s", (task.id,))
    new, tasks = await reboot(rig, ScriptedModel(reply("不应该被调用")))
    assert tasks._tasks[task.id].reason == "version_mismatch"
    assert used_today(state_db) == (4096, 0)  # 不能恢复的任务也按上限计入，且只计一次


async def test_recovery_is_refused_when_the_unsettled_attempt_exhausts_the_daily_quota(rigs, state_db):
    rig = await rigs(ScriptedModel(HANG), quota=(3000, 3000))
    task = await rig.submit()
    await wait_attempt(state_db, task)
    await rig.kill()
    model = ScriptedModel(reply("不应该被调用"))
    new, tasks = await reboot(rig, model)
    restored = tasks._tasks[task.id]
    await finished(restored)
    assert (restored.status, restored.reason) == ("interrupted", "quota_exhausted") and model.calls == []
    assert used_today(state_db) == (4096, 0)


async def test_quota_runs_out_between_calls_and_the_task_ends_with_its_own_code(rigs, state_db):
    # 额度 100：第一次调用时还有余量（0 < 100），用掉 120；第二次调用前预留被拒绝，不发请求
    model = ScriptedModel(reply("", ("get_positions", {}), input_tokens=100, output_tokens=20), reply("不应该被调用"))
    rig = await rigs(model, quota=(100, 100))
    task = await rig.submit()
    await finished(task)
    assert (task.status, task.error_code) == ("failed", "daily_quota_exceeded") and len(model.calls) == 1
    assert used_today(state_db) == (120, 0)


async def test_failed_call_releases_its_reservation_without_charging(rigs, state_db):
    from app.model import ModelError

    rig = await rigs(ScriptedModel(ModelError("boom", transient=False)), quota=QUOTA)
    task = await rig.submit()
    await finished(task)
    assert task.status == "failed" and used_today(state_db) == (0, 0)


async def test_cancelled_call_is_charged_at_the_reserved_limit(rigs, state_db):
    rig = await rigs(ScriptedModel(HANG), quota=QUOTA)
    task = await rig.submit()
    await wait_attempt(state_db, task)
    await rig.tasks.cancel(1001, task.id)
    await finished(task)
    # 取消时调用有没有计费未知：按预留上限计入，释放预留；进程还活着，不留着等重启
    assert used_today(state_db) == (4096, 0)


async def test_deleting_the_conversation_does_not_reset_the_quota(rigs, state_db):
    rig = await rigs(ScriptedModel(reply("你好", input_tokens=100, output_tokens=20)), quota=QUOTA)
    task = await rig.submit()
    await finished(task)
    assert rig.journal.delete(1001, task.conversation_id)
    assert used_today(state_db) == (120, 0)


async def test_old_usage_rows_are_purged_but_recent_ones_stay(rigs, state_db):
    rig = await rigs(ScriptedModel(), quota=QUOTA)
    today = TODAY()
    with psycopg.connect(state_db, autocommit=True) as conn:
        for age in (0, USAGE_RETENTION_DAYS, USAGE_RETENTION_DAYS + 1, 30):
            conn.execute("insert into agent_runtime.usage_daily (user_id, day, tokens) values (7, %s, 1)",
                         (today - timedelta(days=age),))
    rig.journal.purge()
    left = {r[0] for r in rows(state_db, "select day from agent_runtime.usage_daily where user_id=7")}
    assert left == {today, today - timedelta(days=USAGE_RETENTION_DAYS)}
