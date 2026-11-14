"""checkpoint 的装配与存储（ADR 0029 F2）：序列化允许列表、版本校验、迁移、运行账号权限、清理与级联删除。"""

import asyncio
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import psycopg
import pytest
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from app import checkpointing
from app.checkpointing import (
    PINNED_VERSIONS,
    CheckpointUntrusted,
    CheckpointVersionMismatch,
    StrictSerde,
    expected_saver_version,
    open_saver,
)
from app.journal import TurnJournal
from app.journal_migrate import migrate
from app.model import ModelUsage
from app.quota import TZ
from app.tasks import Task

pytestmark = pytest.mark.anyio
ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Intruder:
    value: int


# ---- 序列化：显式类型允许列表，禁止 pickle 回退 ----


def test_allowed_state_types_round_trip():
    serde = StrictSerde()
    usage = ModelUsage(10, 20, 3, {"deepseek": {"calls": 1}}, carried_output_tokens=5)
    value = {"messages": [{"role": "user", "content": "你好"}], "usage": usage, "tool_calls": [{"name": "x"}]}
    assert serde.loads_typed(serde.dumps_typed(value)) == value


def test_type_outside_the_allowlist_is_rejected_not_silently_downgraded():
    data = JsonPlusSerializer(allowed_msgpack_modules=True).dumps_typed({"usage": Intruder(1)})
    with pytest.raises(CheckpointUntrusted, match="Intruder"):
        StrictSerde().loads_typed(data)
    # 对照：LangGraph 默认的序列化器会放行（或把它还原成原始 dict），都不是我们要的
    assert JsonPlusSerializer().loads_typed(data) is not None


def test_pickle_and_json_payloads_are_refused():
    import pickle

    serde = StrictSerde()
    for tag in ("pickle", "json"):
        with pytest.raises(CheckpointUntrusted):
            serde.loads_typed((tag, pickle.dumps({"a": 1})))
    assert serde.pickle_fallback is False
    # 写出时也没有 pickle 回退：msgpack 编码不了的对象直接报错，不会悄悄 pickle
    with pytest.raises(Exception, match="Type is not msgpack serializable|not msgpack"):
        serde.dumps_typed({"x": object()})


def test_compile_time_allowlist_extension_cannot_widen_the_list():
    serde = StrictSerde()
    assert serde.with_msgpack_allowlist([("builtins", "object")]) is serde


# ---- 版本 ----


def test_pyproject_pins_match_the_versions_the_code_expects():
    text = (ROOT / "agent" / "pyproject.toml").read_text()
    for package, version in PINNED_VERSIONS.items():
        assert re.search(rf'"{re.escape(package)}=={re.escape(version)}"', text), package
    assert checkpointing.check_package_versions() is None


async def test_unexpected_installed_version_refuses_to_start(monkeypatch):
    monkeypatch.setitem(PINNED_VERSIONS, "langgraph-checkpoint-postgres", "0.0.1")
    with pytest.raises(CheckpointVersionMismatch):
        await open_saver("postgresql://unused")


@pytest.fixture
def state_db(eval_db):
    with eval_db.scratch_db() as url:
        migrate(url)
        migrate(url)  # 可重复
        yield url


def test_startup_refuses_when_saver_tables_are_missing_or_at_another_version(state_db):
    with psycopg.connect(state_db, autocommit=True) as conn:
        conn.execute("delete from agent_runtime.checkpoint_migrations where v=%s", (expected_saver_version(),))
    with pytest.raises(CheckpointVersionMismatch):
        TurnJournal(state_db)
    with psycopg.connect(state_db, autocommit=True) as conn:
        conn.execute("drop table agent_runtime.checkpoint_migrations")
    with pytest.raises(CheckpointVersionMismatch):
        TurnJournal(state_db)


def test_startup_refuses_when_journal_schema_is_old(eval_db):
    with eval_db.scratch_db() as url:
        migrate(url, upto=2, saver=False)
        with pytest.raises(RuntimeError, match="版本不匹配"):
            TurnJournal(url)


async def test_runtime_never_runs_saver_ddl(state_db, monkeypatch):
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    async def forbidden(self):
        raise AssertionError("运行时不允许调用 setup()")

    monkeypatch.setattr(AsyncPostgresSaver, "setup", forbidden)
    saver = await open_saver(state_db)
    await saver.conn.close()


# ---- 迁移：空库与升级 ----


def test_migration_on_empty_database_creates_runtime_and_saver_tables(state_db):
    with psycopg.connect(state_db) as conn:
        tables = {r[0] for r in conn.execute("select table_name from information_schema.tables "
                                              "where table_schema='agent_runtime'")}
        versions = [r[0] for r in conn.execute("select version from agent_runtime.schema_migration order by 1")]
        saver_version = conn.execute("select max(v) from agent_runtime.checkpoint_migrations").fetchone()[0]
    assert {"task_projection", "turn_event", "checkpoints", "checkpoint_blobs", "checkpoint_writes",
            "checkpoint_migrations"} <= tables
    assert versions == [1, 2, 3, 4] and saver_version == expected_saver_version()


def test_migration_upgrades_a_v2_database_keeping_its_rows(eval_db):
    with eval_db.scratch_db() as url:
        migrate(url, upto=2, saver=False)  # 升级前：只有 V1、V2，没有 saver 表
        task_id = uuid.uuid4().hex
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute("insert into agent_runtime.task_projection (task_id,user_id,conversation_id,owner_id,status,"
                         "request_hash,snapshot) values (%s,1,'c','o','completed','h','{}')", (task_id,))
        migrate(url)
        with psycopg.connect(url) as conn:
            row = conn.execute("select epoch,recover_count,cancel_requested,fingerprint,is_admin from "
                               "agent_runtime.task_projection where task_id=%s", (task_id,)).fetchone()
            assert row == (1, 0, False, None, False)
            assert conn.execute("select count(*) from agent_runtime.checkpoints").fetchone()[0] == 0
        TurnJournal(url).close()


# ---- 运行账号：只有 DML，不能建表，但够用 ----


def test_runtime_role_cannot_create_tables_but_can_run_the_journal_and_saver(state_db):
    role = f"f2_runtime_{uuid.uuid4().hex[:8]}"
    grants = (ROOT / "deploy/app/seed/runtime_grants.sql").read_text().replace("kurumi_agent_audit", f"{role}_audit")
    grants = grants.replace("kurumi_agent", role)
    admin_url = psycopg.conninfo.conninfo_to_dict(state_db)
    dbname = admin_url["dbname"]
    with psycopg.connect(state_db, autocommit=True) as conn:
        conn.execute(f"create role {role} login password 'x'")
        conn.execute(f"create role {role}_audit nologin")
        conn.execute(f"grant connect on database {dbname} to {role}")
        conn.execute(grants)
    runtime_url = psycopg.conninfo.make_conninfo(state_db, user=role, password="x")
    try:
        with psycopg.connect(runtime_url, autocommit=True) as conn:
            for statement in ("create table agent_runtime.x(a int)", "create index on agent_runtime.checkpoints(v)",
                              "alter table agent_runtime.checkpoints add column y int",
                              "drop table agent_runtime.checkpoint_writes"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)
        # 运行账号下走一遍真实路径：创建任务、写 checkpoint、写引用、终态删除
        journal = TurnJournal(runtime_url)
        try:
            task = Task(uuid.uuid4().hex, 7, uuid.uuid4().hex, "问题")
            journal.create(task, None, 2)
            # 用户日额度：预留、结算、读取、过期清理都只需要 DML
            today = datetime.now(TZ).date()
            assert journal.usage_reserve(7, today, 100, 1000)
            journal.usage_settle(7, today, 100, 40)
            assert journal.usage_used(7, today) == 40
            journal.purge()

            async def exercise():
                saver = await open_saver(runtime_url)
                try:
                    from langgraph.checkpoint.base import empty_checkpoint

                    config = {"configurable": {"thread_id": task.id, "checkpoint_ns": ""}}
                    metadata = {"source": "loop", "step": 0, "parents": {}}
                    saved = await saver.aput(config, empty_checkpoint(), metadata, {})
                    await saver.aput_writes(saved, [("messages", [{"role": "user", "content": "x"}])], "t1")
                    journal.checkpoint_committed(task.id, saved["configurable"]["checkpoint_id"])
                    assert (await saver.aget_tuple(saved)) is not None
                finally:
                    await saver.conn.close()

            asyncio.run(exercise())
            task.status = "completed"
            journal.append(task.id, "task.finished", {}, source="system", snapshot=task.snapshot())
            with psycopg.connect(state_db) as conn:
                assert conn.execute("select count(*) from agent_runtime.checkpoints where thread_id=%s",
                                    (task.id,)).fetchone()[0] == 0
        finally:
            journal.close()
    finally:
        with psycopg.connect(state_db, autocommit=True) as conn:
            conn.execute(f"drop owned by {role}, {role}_audit")
            conn.execute(f"drop role {role}")
            conn.execute(f"drop role {role}_audit")


# ---- 清理：终态、到期、孤儿、会话删除 ----


def put_thread(url: str, task_id: str) -> None:
    """直接给任务放一份 saver 数据（checkpoint、blob、pending write）。"""
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("insert into agent_runtime.checkpoints (thread_id,checkpoint_ns,checkpoint_id,checkpoint,metadata)"
                     " values (%s,'',%s,'{}','{}')", (task_id, uuid.uuid4().hex))
        conn.execute("insert into agent_runtime.checkpoint_blobs (thread_id,checkpoint_ns,channel,version,type,blob)"
                     " values (%s,'','c','1','null',null)", (task_id,))
        conn.execute("insert into agent_runtime.checkpoint_writes (thread_id,checkpoint_ns,checkpoint_id,task_id,idx,"
                     "channel,type,blob) values (%s,'',%s,'t',0,'c','null','')", (task_id, uuid.uuid4().hex))


def thread_rows(url: str, task_id: str) -> int:
    with psycopg.connect(url) as conn:
        return sum(conn.execute(f"select count(*) from agent_runtime.{t} where thread_id=%s", (task_id,)).fetchone()[0]
                   for t in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"))


def test_purge_keeps_only_young_unfinished_threads_and_removes_orphans(state_db):
    journal = TurnJournal(state_db)
    try:
        young = Task(uuid.uuid4().hex, 1, uuid.uuid4().hex, "年轻的未终态任务", status="running")
        old = Task(uuid.uuid4().hex, 1, uuid.uuid4().hex, "超过一天的未终态任务", status="running")
        done = Task(uuid.uuid4().hex, 1, uuid.uuid4().hex, "已完成的任务", status="completed")
        for task in (young, old, done):
            journal.create(task, None, 5)
            put_thread(state_db, task.id)
        orphan = uuid.uuid4().hex
        put_thread(state_db, orphan)
        with psycopg.connect(state_db, autocommit=True) as conn:
            conn.execute("update agent_runtime.task_projection set created_at=now()-interval '25 hours' "
                         "where task_id=%s", (old.id,))
        journal.purge()
        assert thread_rows(state_db, young.id) == 3
        assert thread_rows(state_db, old.id) == thread_rows(state_db, done.id) == thread_rows(state_db, orphan) == 0
    finally:
        journal.close()


def test_conversation_delete_cascades_to_threads_of_all_its_tasks(state_db):
    journal = TurnJournal(state_db)
    try:
        conversation = uuid.uuid4().hex
        mine = [Task(uuid.uuid4().hex, 1, conversation, "q", status="completed") for _ in range(2)]
        other = Task(uuid.uuid4().hex, 1, uuid.uuid4().hex, "别的会话", status="running")
        for task in (*mine, other):
            journal.create(task, None, 5)
            put_thread(state_db, task.id)
        assert journal.delete(1, conversation)
        assert [thread_rows(state_db, t.id) for t in mine] == [0, 0]
        assert thread_rows(state_db, other.id) == 3
    finally:
        journal.close()


def test_lease_takes_over_epoch_of_unfinished_tasks_only(state_db):
    first = TurnJournal(state_db)
    running = Task(uuid.uuid4().hex, 1, uuid.uuid4().hex, "q", status="running")
    done = Task(uuid.uuid4().hex, 1, uuid.uuid4().hex, "q", status="completed")
    first.create(running, None, 5)
    first.create(done, None, 5)
    assert first.epoch_of(running.id) == 1
    first.close()
    second = TurnJournal(state_db)
    try:
        assert second.epoch_of(running.id) == 2 and second.epoch_of(done.id) is None
        with psycopg.connect(state_db) as conn:
            assert conn.execute("select epoch from agent_runtime.task_projection where task_id=%s",
                                (running.id,)).fetchone()[0] == 2
    finally:
        second.close()


def test_migration_refuses_when_installed_versions_are_not_the_pinned_ones(monkeypatch):
    monkeypatch.setitem(PINNED_VERSIONS, "langgraph-checkpoint-postgres", "0.0.1")
    with pytest.raises(CheckpointVersionMismatch):
        checkpointing.setup_saver("postgresql://unused")
