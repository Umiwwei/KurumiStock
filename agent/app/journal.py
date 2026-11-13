"""持久交互事件与派生投影。单实例租约；重启只恢复记录，不重放模型或业务操作。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from functools import partial
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from .context_policy import EXTERNAL_ANSWER_PLACEHOLDER, answer_policy, policy
from .memory import Message

_active_turn: ContextVar[tuple[TurnJournal, str] | None] = ContextVar("journal_turn", default=None)
_LEASE = 642_912_407


async def record(kind: str, payload: dict[str, Any], *, source: str) -> None:
    active = _active_turn.get()
    if active is not None:
        journal, task_id = active
        await journal.acall("append", task_id, kind, payload, source=source)


@contextmanager
def recording(journal: TurnJournal | None, task_id: str):
    token = _active_turn.set((journal, task_id) if journal is not None else None)
    try:
        yield
    finally:
        _active_turn.reset(token)


def request_hash(text: str, conversation_id: str | None) -> str:
    return hashlib.sha256(json.dumps([text, conversation_id], ensure_ascii=False).encode()).hexdigest()


class TurnJournal:
    def __init__(self, url: str):
        self._conn = psycopg.connect(url, autocommit=True, connect_timeout=5,
                                     options="-c statement_timeout=3000 -c lock_timeout=1000")
        self.owner_id = uuid.uuid4().hex
        try:
            if not self._conn.execute("select pg_try_advisory_lock(%s)", (_LEASE,)).fetchone()[0]:
                raise RuntimeError("交互状态库已由另一个 Agent 实例使用；本版本不支持多实例租约转移")
            row = self._conn.execute("select version from agent_runtime.schema_migration order by version desc limit 1")
            if row.fetchone() != (2,):
                raise RuntimeError("交互状态库版本不匹配，请先运行 app.journal_migrate")
            self.purge()
        except BaseException:
            self._conn.close()
            raise
        # 同一连接的事务必须串行；网络等待始终发生在专用线程，不阻塞 HTTP 事件循环。
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="turn-journal")

    async def acall(self, method: str, *args, **kwargs):
        call = partial(getattr(self, method), *args, **kwargs)
        work = asyncio.get_running_loop().run_in_executor(self._executor, copy_context().run, call)
        cancelled = False
        while True:
            try:
                result = await asyncio.shield(work)
                break
            except asyncio.CancelledError:
                # 取消不能让下一条事务抢在本次提交前执行，或删除后再写回。
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError
        return result

    async def aclose(self) -> None:
        await asyncio.to_thread(self.close)

    def close(self) -> None:
        self._executor.shutdown(wait=True)
        self._conn.close()

    def purge(self) -> None:
        with self._conn.transaction():
            self._conn.execute("delete from agent_runtime.turn_event where expires_at <= now()")
            self._conn.execute("delete from agent_runtime.task_projection where expires_at <= now()")
            self._conn.execute("update agent_runtime.task_projection set idempotency_hash=null "
                               "where created_at < now()-interval '1 day' and idempotency_hash is not null")

    def existing(self, user_id: int, key: str, text: str, conversation_id: str | None) -> dict | None:
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        row = self._conn.execute("select request_hash,snapshot from agent_runtime.task_projection where "
                                 "user_id=%s and idempotency_hash=%s and created_at>now()-interval '1 day'",
                                 (user_id, key_hash)).fetchone()
        if row is None:
            return None
        if row[0] != request_hash(text, conversation_id):
            raise ValueError("idempotency_conflict")
        return row[1]

    def create(self, task, conversation_id: str | None, max_per_user: int) -> dict | None:
        """原子地做幂等、本人活动数和同会话准入；返回已存在的任务投影。"""
        fingerprint = request_hash(task.message, conversation_id)
        key = hashlib.sha256(task.idempotency_key.encode()).hexdigest() if task.idempotency_key else None
        with self._conn.transaction():
            # 锁的是用户，两个不同会话也不能同时绕过每用户活动数限制。
            self._conn.execute("select pg_advisory_xact_lock(%s)", (task.user_id,))
            if key:
                self._conn.execute("update agent_runtime.task_projection set idempotency_hash=null "
                                   "where user_id=%s and idempotency_hash=%s "
                                   "and created_at<=now()-interval '1 day'", (task.user_id, key))
                old = self._conn.execute("select request_hash, snapshot from agent_runtime.task_projection "
                                         "where user_id=%s and idempotency_hash=%s "
                                         "and created_at>now()-interval '1 day'", (task.user_id, key)).fetchone()
                if old:
                    if old[0] != fingerprint:
                        raise ValueError("idempotency_conflict")
                    return old[1]
            if self._conn.execute("select 1 from agent_runtime.task_projection where user_id=%s "
                                  "and conversation_id=%s and status in ('queued', 'running')",
                                  (task.user_id, task.conversation_id)).fetchone():
                raise ValueError("conversation_busy")
            count = self._conn.execute("select count(*) from agent_runtime.task_projection where user_id=%s "
                                       "and status in ('queued', 'running')", (task.user_id,)).fetchone()[0]
            if count >= max_per_user:
                raise ValueError("task_limit_exceeded")
            self._conn.execute("insert into agent_runtime.task_projection "
                               "(task_id,user_id,conversation_id,owner_id,status,request_hash,"
                               "idempotency_hash,snapshot,grant_id,grant_not_after) "
                               "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,to_timestamp(%s))",
                               (task.id, task.user_id, task.conversation_id, self.owner_id, task.status,
                                fingerprint, key, Jsonb(task.snapshot()), task._grant_id, task._grant_not_after))
            self.append(task.id, "user.message", {"text": task.message, "user_id": task.user_id,
                                                 "conversation_id": task.conversation_id,
                                                 "created_at": task.created_at}, source="user")
        return None

    def append(self, task_id: str, kind: str, payload: dict[str, Any], *, source: str,
               snapshot: dict | None = None) -> None:
        with self._conn.transaction():
            row = self._conn.execute("update agent_runtime.task_projection set event_seq=event_seq+1 "
                                     "where task_id=%s returning event_seq", (task_id,)).fetchone()
            if row is None:
                raise RuntimeError("交互记录已删除，不能继续追加")
            self._conn.execute("insert into agent_runtime.turn_event (task_id,seq,kind,source,payload,expires_at) "
                               "values (%s,%s,%s,%s,%s,now()+(%s * interval '1 day'))",
                               (task_id, row[0], kind, source, Jsonb(payload),
                                policy(source).retention_days if kind in ("tool.result", "retrieval.hit") else 14))
            if snapshot is not None:
                self._conn.execute("update agent_runtime.task_projection set status=%s,snapshot=%s where task_id=%s",
                                   (snapshot["status"], Jsonb(snapshot), task_id))

    def task_exists(self, task_id: str) -> bool:
        return self._conn.execute("select 1 from agent_runtime.task_projection where task_id=%s",
                                  (task_id,)).fetchone() is not None

    def grant_of(self, task_id: str) -> str | None:
        row = self._conn.execute("select grant_id from agent_runtime.task_projection where task_id=%s",
                                 (task_id,)).fetchone()
        return row[0] if row else None

    def unrevoked_grants(self) -> list[tuple[str, str]]:
        """终态但授权引用还在的任务：撤销没成功（Java 不可用）或进程在撤销前退出。清扫任务据此补撤销。"""
        return self._conn.execute("select task_id,grant_id from agent_runtime.task_projection "
                                  "where grant_id is not null and status not in ('queued','running') "
                                  "order by created_at limit 100").fetchall()

    def conversation_grants(self, user_id: int, conversation_id: str) -> list[tuple[str, str]]:
        return self._conn.execute("select task_id,grant_id from agent_runtime.task_projection "
                                  "where user_id=%s and conversation_id=%s and grant_id is not null",
                                  (user_id, conversation_id)).fetchall()

    def clear_grant(self, task_id: str) -> None:
        """授权已撤销：不再保留引用。任务行已经删除时什么也不做。"""
        self._conn.execute("update agent_runtime.task_projection set grant_id=null where task_id=%s", (task_id,))

    def snapshots(self, *, active_only: bool = False) -> list[tuple[int, dict]]:
        return self._conn.execute("select user_id,snapshot from agent_runtime.task_projection "
                                  "where expires_at > now() and (not %s or status in ('queued','running')) "
                                  "order by created_at,task_id", (active_only,)).fetchall()

    def snapshot(self, user_id: int, task_id: str) -> dict | None:
        row = self._conn.execute("select snapshot from agent_runtime.task_projection "
                                 "where user_id=%s and task_id=%s and expires_at>now()", (user_id, task_id)).fetchone()
        return row[0] if row else None

    def page(self, user_id: int, status: str | None, limit: int, boundary: tuple | None) -> list[dict]:
        timestamp, task_id = boundary or (None, None)
        rows = self._conn.execute("select snapshot from agent_runtime.task_projection where user_id=%s "
                                  "and expires_at>now() and (%s::text is null or status=%s) "
                                  "and (%s::float8 is null or ((snapshot->>'createdAt')::float8,task_id)<(%s,%s)) "
                                  "order by (snapshot->>'createdAt')::float8 desc,task_id desc limit %s",
                                  (user_id, status, status, timestamp, timestamp, task_id, limit)).fetchall()
        return [row[0] for row in rows]

    def last_terminal(self, user_id: int, task_id: str) -> dict | None:
        row = self._conn.execute("select e.payload from agent_runtime.turn_event e "
                                 "join agent_runtime.task_projection t using(task_id) where t.user_id=%s "
                                 "and t.task_id=%s and e.kind='stream.event' "
                                 "and e.payload->>'type' in ('done','error') "
                                 "and e.expires_at>now() and t.expires_at>now() order by e.seq desc limit 1",
                                 (user_id, task_id)).fetchone()
        return row[0] if row else None

    def events(self, user_id: int, task_id: str, *, wire: bool = False) -> list[dict]:
        rows = self._conn.execute("select e.kind,e.source,e.payload from agent_runtime.turn_event e "
                                  "join agent_runtime.task_projection t using(task_id) "
                                  "where t.user_id=%s and t.task_id=%s and e.expires_at > now() "
                                  "and t.expires_at>now() order by e.seq",
                                  (user_id, task_id)).fetchall()
        return [payload if wire else {"kind": kind, "source": source, "payload": payload}
                for kind, source, payload in rows if not wire or kind == "stream.event"]

    def history(self, user_id: int, conversation_id: str, max_chars: int | None = None) -> list[Message]:
        rows = self._conn.execute("select e.payload from agent_runtime.turn_event e "
                                  "join agent_runtime.task_projection t using(task_id) where t.user_id=%s "
                                  "and t.conversation_id=%s and e.kind='turn.completed' and e.expires_at>now() "
                                  "and t.expires_at>now() "
                                  "order by t.created_at desc,t.task_id desc limit 10",
                                  (user_id, conversation_id)).fetchall()
        result: list[Message] = []
        for (payload,) in reversed(rows):
            sources = tuple(payload.get("sources", ()))
            answer = payload["answer"] if answer_policy(sources).retain_context else EXTERNAL_ANSWER_PLACEHOLDER
            calls = tuple((call[0], call[1]) for call in payload.get("tool_calls", ()))
            result += [Message("user", payload["user"]), Message("assistant", answer, sources, calls)]
        if max_chars is not None:
            while len(result) > 2 and sum(len(m.content) for m in result) > max_chars:
                del result[:2]
        return result

    def turn_index(self, user_id: int, conversation_id: str) -> int:
        return self._conn.execute("select count(*) from agent_runtime.turn_event e "
                                  "join agent_runtime.task_projection t using(task_id) where t.user_id=%s "
                                  "and t.conversation_id=%s and e.kind='turn.completed' and e.expires_at>now() "
                                  "and t.expires_at>now()",
                                  (user_id, conversation_id)).fetchone()[0] + 1

    def append_turn(self, user_id: int, conversation_id: str, user_text: str, answer: str, *,
                    sources: tuple[str, ...] = (), tool_calls: tuple[tuple[str, bool], ...] = ()) -> None:
        active = _active_turn.get()
        if active is not None:
            self.append(active[1], "turn.completed", {"user": user_text, "answer": answer,
                        "sources": list(sources), "tool_calls": list(tool_calls)}, source="user")

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex

    def delete(self, user_id: int, conversation_id: str) -> bool:
        # 调用方必须先取消会话里的活动任务并等待结束，避免删除后重新写回。
        return self._conn.execute("delete from agent_runtime.task_projection where user_id=%s "
                                  "and conversation_id=%s", (user_id, conversation_id)).rowcount > 0
