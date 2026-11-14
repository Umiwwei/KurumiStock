import asyncio
import json
import stat
import threading
import uuid

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.auth import CurrentUser
from app.context_policy import EXTERNAL_ANSWER_PLACEHOLDER
from app.journal import TurnJournal
from app.journal_export import export
from app.journal_migrate import migrate
from app.kurumi.client import KurumiClient
from app.main import create_app
from app.prompts import Prompt
from app.runner import TurnRunner
from app.tasks import Task, TaskRegistry, TaskRejected
from app.tools.registry import ToolExecutor
from app.tracing import NoopTracer
from tests.conftest import TEST_SERVICE_TOKEN, FakeModel, make_token, reply

pytestmark = pytest.mark.anyio
USER = CurrentUser(1001, "alice", False, "delegation-never-persist-this")


async def test_database_wait_does_not_block_loop_and_cancel_waits_for_commit(state_db, monkeypatch):
    journal = TurnJournal(state_db)
    entered, release = threading.Event(), threading.Event()
    calls = []

    def slow():
        entered.set()
        assert release.wait(5)
        calls.append("committed")

    monkeypatch.setattr(journal, "purge", slow)
    work = asyncio.create_task(journal.acall("purge"))
    try:
        async with asyncio.timeout(2):
            while not entered.is_set():
                await asyncio.sleep(0.001)
        # 能运行到这里即表明数据库线程等待期间事件循环仍能调度。
        work.cancel()
        await asyncio.sleep(0.01)
        assert not work.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await work
        assert calls == ["committed"]
    finally:
        release.set()
        await journal.aclose()


@pytest.fixture
def state_db(eval_db):
    with eval_db.scratch_db() as url:
        migrate(url)
        migrate(url)  # 迁移必须可重复，且不改业务 schema。
        yield url


def runner(journal, http, *script):
    return TurnRunner(FakeModel(*script), ToolExecutor(KurumiClient(http, TEST_SERVICE_TOKEN)), journal,
                      Prompt("system", 2, "测试"), NoopTracer())


async def test_restart_replay_history_and_idempotency(state_db):
    http = httpx.AsyncClient(base_url="http://java.test", transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"items": []})))
    journal = TurnJournal(state_db)
    tasks = TaskRegistry(runner(journal, http, reply("", ("get_positions", {})), reply("没有持仓")),
                         enabled=True, journal=journal)
    task, _ = await tasks.create(USER, "查持仓", None, idempotency_key="request-one")
    await task._worker
    assert task.status == "completed"
    events = journal.events(USER.user_id, task.id)
    assert {e["kind"] for e in events} >= {"user.message", "tool.call", "tool.result", "turn.completed"}
    assert USER.token not in json.dumps(events)
    assert TEST_SERVICE_TOKEN not in json.dumps(events)
    snapshot = task.snapshot()
    await tasks.shutdown()
    journal.close()

    journal = TurnJournal(state_db)
    try:
        tasks = TaskRegistry(runner(journal, http), enabled=True, journal=journal)
        assert not tasks._tasks  # 终态任务不在启动时全量装入 API 内存。
        restored = tasks.get(USER.user_id, task.id)
        assert restored.snapshot() == snapshot
        assert tasks.get(1002, task.id) is None
        history = journal.history(USER.user_id, task.conversation_id)
        assert [m.content for m in history] == ["查持仓", EXTERNAL_ANSWER_PLACEHOLDER]
        assert all(m.role != "tool" for m in history)
        again, created = await tasks.create(USER, "查持仓", None, idempotency_key="request-one")
        assert not created and again.id == task.id
        with pytest.raises(TaskRejected, match="idempotency_conflict"):
            await tasks.create(USER, "不同的问题", None, idempotency_key="request-one")
        replay = tasks.replay(restored, 0)
        assert replay[-1]["type"] == "done"
        assert tasks.replay(restored, replay[-1]["seq"]) == []
    finally:
        journal.close()
        await http.aclose()


async def test_restart_marks_unfinished_task_interrupted(state_db):
    journal = TurnJournal(state_db)
    task = Task(uuid.uuid4().hex, USER.user_id, uuid.uuid4().hex, "长任务", status="running", answer="部分回答")
    journal.create(task, None, 2)
    journal.close()  # 模拟上个进程没有执行 shutdown。
    journal = TurnJournal(state_db)
    async with httpx.AsyncClient(base_url="http://java.test") as http:
        try:
            tasks = TaskRegistry(runner(journal, http), enabled=True, journal=journal)
            restored = tasks.get(USER.user_id, task.id)
            assert restored.status == "interrupted" and restored.answer == "部分回答"
            assert restored._user is None
            assert tasks.replay(restored, 0)[-1]["code"] == "interrupted"
        finally:
            journal.close()


async def test_payload_retention_and_owned_deletion(state_db):
    journal = TurnJournal(state_db)
    task = Task(uuid.uuid4().hex, USER.user_id, uuid.uuid4().hex, "问题")
    journal.create(task, None, 2)
    journal.append(task.id, "tool.result", {"content": "业务快照"}, source="business")
    with psycopg.connect(state_db) as connection:
        connection.execute("update agent_runtime.turn_event set expires_at=now()-interval '1 second' "
                           "where kind='tool.result'")
    journal.purge()
    assert [e["kind"] for e in journal.events(USER.user_id, task.id)] == ["user.message"]
    assert not journal.delete(1002, task.conversation_id)
    assert journal.events(USER.user_id, task.id)
    assert journal.delete(USER.user_id, task.conversation_id)
    assert not journal.events(USER.user_id, task.id)
    journal.close()


async def test_second_runtime_cannot_take_over_active_store(state_db):
    journal = TurnJournal(state_db)
    try:
        with pytest.raises(RuntimeError, match="另一个 Agent"):
            TurnJournal(state_db)
    finally:
        journal.close()


async def test_failed_startup_purge_releases_lease(state_db, monkeypatch):
    original = TurnJournal.purge

    def fail(_):
        raise RuntimeError("purge failed")

    monkeypatch.setattr(TurnJournal, "purge", fail)
    with pytest.raises(RuntimeError, match="purge failed"):
        TurnJournal(state_db)
    monkeypatch.setattr(TurnJournal, "purge", original)
    journal = TurnJournal(state_db)
    journal.close()


async def test_idempotency_can_be_reused_after_one_day_without_purge(state_db):
    journal = TurnJournal(state_db)
    try:
        old = Task(uuid.uuid4().hex, USER.user_id, uuid.uuid4().hex, "旧请求", status="completed",
                   idempotency_key="reused-key")
        journal.create(old, None, 2)
        with psycopg.connect(state_db) as conn:
            conn.execute("update agent_runtime.task_projection set created_at=now()-interval '2 days'")
        assert journal.existing(USER.user_id, "reused-key", "新请求", None) is None
        new = Task(uuid.uuid4().hex, USER.user_id, uuid.uuid4().hex, "新请求", idempotency_key="reused-key")
        assert journal.create(new, None, 2) is None
        assert journal.existing(USER.user_id, "reused-key", "新请求", None)["taskId"] == new.id
    finally:
        journal.close()


async def test_eval_export_is_private_review_draft(state_db, monkeypatch, tmp_path):
    journal = TurnJournal(state_db)
    task = Task(uuid.uuid4().hex, USER.user_id, uuid.uuid4().hex, "查持仓")
    journal.create(task, None, 2)
    journal.append(task.id, "tool.result", {"content": "private-business-snapshot"}, source="business")
    monkeypatch.setenv("AGENT_AUDIT_DB_URL", state_db)
    path = tmp_path / "draft.json"
    export(USER.user_id, task.id, path)
    draft = json.loads(path.read_text())
    assert draft["status"] == "needs_human_review"
    assert draft["case_draft"]["turns"] == [{"user": "查持仓"}]
    assert "private-business-snapshot" not in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        export(USER.user_id, task.id, path)
    with pytest.raises(ValueError):
        export(1002, task.id, tmp_path / "other-user.json")
    with psycopg.connect(state_db) as conn:
        conn.execute("update agent_runtime.task_projection set expires_at=now()-interval '1 second'")
    with pytest.raises(ValueError):
        export(USER.user_id, task.id, tmp_path / "expired.json")
    journal.close()


async def test_persistent_pagination_and_expired_cache(state_db):
    journal = TurnJournal(state_db)
    ids = []
    for offset in range(3):
        task = Task(uuid.uuid4().hex, USER.user_id, uuid.uuid4().hex, "问题", status="completed", answer="回答",
                    created_at=1_800_000_000.0 + offset)
        journal.create(task, None, 2)
        ids.append(task.id)
    async with httpx.AsyncClient(base_url="http://java.test") as http:
        tasks = TaskRegistry(runner(journal, http), enabled=True, journal=journal)
        first, cursor = tasks.list(USER.user_id, limit=1)
        second, next_cursor = tasks.list(USER.user_id, limit=1, cursor=cursor)
        third, end = tasks.list(USER.user_id, limit=1, cursor=next_cursor)
        assert [first[0].id, second[0].id, third[0].id] == list(reversed(ids)) and end is None
        with psycopg.connect(state_db) as conn:
            conn.execute("update agent_runtime.task_projection set expires_at=now()-interval '1 second' "
                         "where task_id=%s", (first[0].id,))
        assert tasks.get(USER.user_id, first[0].id) is None
        assert tasks.replay(first[0], 0) == []
    journal.close()


async def test_http_delete_removes_owned_persistent_history_and_tasks(state_db, settings):
    configured = settings.model_copy(update={"agent_db_url": SecretStr(state_db), "tasks_enabled": True})
    app = create_app(configured, model=FakeModel(reply("回答")))
    owner = {"Authorization": f"Bearer {make_token(USER.user_id)}"}
    other = {"Authorization": f"Bearer {make_token(1002)}"}
    with TestClient(app) as client:
        response = client.post("/v1/chat", json={"message": "问题"}, headers=owner)
        # 带 saver 的运行器上，/v1/chat 没有 thread_id 也必须正常完成（不是以 internal 错误结束）
        assert response.status_code == 200 and "event: done" in response.text and "event: error" not in response.text
        tasks = client.get("/v1/tasks?status=all", headers=owner).json()["items"]
        conversation = tasks[0]["conversationId"]
        assert client.delete(f"/v1/conversations/{conversation}", headers=other).status_code == 204
        assert client.get("/v1/tasks?status=all", headers=owner).json()["items"]
        assert client.delete(f"/v1/conversations/{conversation}", headers=owner).status_code == 204
        assert client.get("/v1/tasks?status=all", headers=owner).json()["items"] == []
        assert app.state.chat.memory.history(USER.user_id, conversation) == []


# ---- 用户日额度（usage_daily，ADR 0029 F3） ----


def test_concurrent_reservations_from_separate_connections_never_oversell(state_db):
    from datetime import date

    from app.journal import reserve_usage

    day = date(2026, 11, 14)
    limit, each, workers = 1000, 400, 12
    for user_id in range(1, 6):
        barrier = threading.Barrier(workers)
        granted: list[bool] = []

        def work(user_id=user_id, barrier=barrier, granted=granted):
            # 每个线程自己的连接：互相之间只有数据库的行锁，没有 Python 里的串行化
            with psycopg.connect(state_db, autocommit=True) as conn:
                barrier.wait()
                granted.append(reserve_usage(conn, user_id, day, each, limit))

        threads = [threading.Thread(target=work) for _ in range(workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        with psycopg.connect(state_db) as conn:
            tokens, reserved = conn.execute("select tokens, reserved_tokens from agent_runtime.usage_daily "
                                            "where user_id=%s and day=%s", (user_id, day)).fetchone()
        # 400、800 通过后已用 800 < 1000，第三笔还能通过（越过上限至多一个预留量），第四笔起全部被拒绝
        assert sum(granted) == 3 and reserved == 1200 and tokens == 0


def test_concurrent_settlements_do_not_lose_updates(state_db):
    from datetime import date

    from app.journal import reserve_usage, settle_usage

    day = date(2026, 11, 14)
    with psycopg.connect(state_db, autocommit=True) as conn:
        for _ in range(10):
            assert reserve_usage(conn, 9, day, 100, 10_000)

    def settle():
        with psycopg.connect(state_db, autocommit=True) as conn:
            settle_usage(conn, 9, day, 100, 30)

    threads = [threading.Thread(target=settle) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with psycopg.connect(state_db) as conn:
        assert conn.execute("select tokens, reserved_tokens from agent_runtime.usage_daily where user_id=9"
                            ).fetchone() \
            == (300, 0)


def test_unsettled_reservations_become_usage_when_the_next_instance_takes_the_lease(state_db):
    from datetime import date

    day = date(2026, 11, 14)
    first = TurnJournal(state_db)
    assert first.usage_reserve(5, day, 4096, 200_000)
    first.usage_settle(5, day, 0, 100)  # 另一次已经结算的调用
    assert first.usage_used(5, day) == 4196
    first.close()  # 进程死在调用中间：4096 的预留没有结算
    with psycopg.connect(state_db) as conn:
        assert conn.execute("select tokens, reserved_tokens from agent_runtime.usage_daily where user_id=5"
                            ).fetchone() \
            == (100, 4096)
    second = TurnJournal(state_db)
    try:
        with psycopg.connect(state_db) as conn:
            # 按预留上限计入，且不再有预留残留；重启后不清零
            assert conn.execute("select tokens, reserved_tokens from agent_runtime.usage_daily "
                                "where user_id=5").fetchone() == (4196, 0)
        assert second.usage_used(5, day) == 4196
    finally:
        second.close()


def test_http_quota_survives_an_agent_restart_and_gates_admission(state_db, settings):
    configured = settings.model_copy(update={"agent_db_url": SecretStr(state_db), "daily_tokens_user": 150})
    owner = {"Authorization": f"Bearer {make_token(USER.user_id)}"}
    with TestClient(create_app(configured, model=FakeModel(reply("回答", input_tokens=100, output_tokens=60)))) as c:
        assert c.post("/v1/chat", json={"message": "问题"}, headers=owner).status_code == 200
        assert c.get("/v1/quota", headers=owner).json() == {"usedTokens": 160, "limitTokens": 150}
    # 重启（新进程、同一个库）：额度不清零，准入仍按已用量拒绝
    with TestClient(create_app(configured, model=FakeModel(reply("不应该被调用")))) as c:
        assert c.get("/v1/quota", headers=owner).json() == {"usedTokens": 160, "limitTokens": 150}
        over = c.post("/v1/chat", json={"message": "再问一个"}, headers=owner)
        assert over.status_code == 429 and over.json() == {"code": "daily_quota_exceeded"}
        assert c.get("/v1/quota", headers={"Authorization": f"Bearer {make_token(1002)}"}).json()["usedTokens"] == 0
