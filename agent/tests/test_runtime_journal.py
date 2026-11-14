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
