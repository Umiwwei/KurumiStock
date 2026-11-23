"""持久交互事件与派生投影。单实例租约；重启只恢复记录，不重放模型或业务操作。"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from datetime import date
from functools import partial
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from .attempts import attempts_enabled, current_attempt
from .checkpointing import check_saver_schema
from .context_policy import EXTERNAL_ANSWER_PLACEHOLDER, answer_policy, policy
from .history_window import HISTORY_MAX_TURNS, stable_window
from .memory import Message

log = logging.getLogger(__name__)
_active_turn: ContextVar[tuple[TurnJournal, str] | None] = ContextVar("journal_turn", default=None)
_LEASE = 642_912_407
SCHEMA_VERSION = 4
TERMINAL_STATUSES = ("completed", "failed", "cancelled", "interrupted")
# 业务快照（工具结果、检索命中）保留期，也是未终态任务 checkpoint 的保留期（ADR 0024、0029）
SNAPSHOT_RETENTION = "1 day"
_CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")


# 用户日额度（usage_daily）的保留天数：只有当天的行会被读，更早的只留作对账和排障，到期由 purge 清理。
# 它不属于任何会话，删除会话不会清零额度
USAGE_RETENTION_DAYS = 7


def reserve_usage(conn: psycopg.Connection, user_id: int, day: date, tokens: int, limit: int) -> bool:
    """原子预留：这一天还有余量（已结算 + 已预留 < limit）才加上 tokens，否则不动并返回 False。

    余量判断和累加是同一条 UPDATE，行锁保证并发的预留逐个判断，不会都看到「还有余量」而一起通过；
    只差一点的最后一笔会越过 limit 至多一个预留量（输入 token 在调用前未知，预留只覆盖输出上限），
    之后的预留都被拒绝。
    """
    with conn.transaction():
        conn.execute("insert into agent_runtime.usage_daily (user_id, day) values (%s, %s) "
                     "on conflict do nothing", (user_id, day))
        row = conn.execute("update agent_runtime.usage_daily set reserved_tokens = reserved_tokens + %s "
                           "where user_id=%s and day=%s and tokens + reserved_tokens < %s returning 1",
                           (tokens, user_id, day, limit)).fetchone()
    return row is not None


def settle_usage(conn: psycopg.Connection, user_id: int, day: date, reserved: int, actual: int) -> None:
    """结算：扣掉预留、加上实际用量（同一条 UPDATE）。预留若已被启动时的孤儿结算转成用量，预留量不会减成负数。"""
    conn.execute("insert into agent_runtime.usage_daily (user_id, day) values (%s, %s) on conflict do nothing",
                 (user_id, day))
    conn.execute("update agent_runtime.usage_daily set reserved_tokens = greatest(reserved_tokens - %s, 0), "
                 "tokens = tokens + %s where user_id=%s and day=%s", (reserved, max(actual, 0), user_id, day))


class EpochLost(RuntimeError):
    """任务的 epoch 已被新实例取走：这个进程是旧进程，不能再写任何状态，必须停止执行（ADR 0029 第 5 条）。"""


async def record(kind: str, payload: dict[str, Any], *, source: str) -> None:
    active = _active_turn.get()
    if active is not None:
        journal, task_id = active
        await journal.acall("append", task_id, kind, payload, source=source)


@contextlib.asynccontextmanager
async def attempt(kind: str, name: str = "", *, reserved_tokens: int = 0):
    """一次外部调用的 attempt。没有开启（不是可恢复的任务）时什么也不记。

    正常返回或抛 Exception 时写 attempt_close；被取消（CancelledError，含停机）时**不写**：调用是否已经计费未知，
    留着 open，恢复时按预留上限计费。结果用 `.close(**info)` 补充用量等信息。
    """
    if not attempts_enabled.get():
        yield _NoAttempt()
        return
    attempt_id = uuid.uuid4().hex
    await record("attempt_open", {"attempt_id": attempt_id, "type": kind, "name": name,
                                  "reserved_tokens": reserved_tokens}, source="system")
    handle = _Attempt(attempt_id)
    token = current_attempt.set(attempt_id)
    closing: dict[str, Any] | None = None
    try:
        yield handle
    except Exception as exc:
        closing = {"ok": False, "error": type(exc).__name__}
        raise
    else:
        closing = {"ok": handle.ok, **handle.info}
    finally:
        current_attempt.reset(token)
        if closing is not None:
            await record("attempt_close", {"attempt_id": attempt_id, **closing}, source="system")


class _NoAttempt:
    id: str | None = None
    ok = True

    def close(self, **info: Any) -> None:
        pass


class _Attempt:
    def __init__(self, attempt_id: str):
        self.id: str | None = attempt_id
        self.ok = True
        self.info: dict[str, Any] = {}

    def close(self, *, ok: bool = True, **info: Any) -> None:
        self.ok = ok
        self.info = info


@contextmanager
def recording(journal: TurnJournal | None, task_id: str, *, attempts: bool = False):
    """attempts：这个任务带 checkpoint（能恢复），外部调用要记 attempt 事件。"""
    token = _active_turn.set((journal, task_id) if journal is not None else None)
    attempts_token = attempts_enabled.set(attempts and journal is not None)
    try:
        yield
    finally:
        attempts_enabled.reset(attempts_token)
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
            if row.fetchone() != (SCHEMA_VERSION,):
                raise RuntimeError("交互状态库版本不匹配，请先运行 app.journal_migrate")
            check_saver_schema(self._conn)
            self._epochs: dict[str, int] = {}
            # 每个任务最近一次发起的外部调用：checkpoint 在节点结束后才写，那时 attempt 上下文已经退出，
            # checkpoint_committed 引用的是「产生这个 checkpoint 的那次调用」
            self._last_attempt: dict[str, str] = {}
            self._take_epochs()
            self._settle_orphan_reservations()
            self.purge()
        except BaseException:
            self._conn.close()
            raise
        # 同一连接的事务必须串行；网络等待始终发生在专用线程，不阻塞 HTTP 事件循环。
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="turn-journal")

    def _take_epochs(self) -> None:
        """取得租约后把所有未终态任务的 epoch +1（同一个事务）。此后只有本进程用新值写，旧进程的迟到写入都会失败。"""
        rows = self._conn.execute("update agent_runtime.task_projection set epoch=epoch+1 "
                                  "where status in ('queued','running') returning task_id,epoch").fetchall()
        self._epochs.update(rows)

    def _settle_orphan_reservations(self) -> None:
        """取得租约后把所有还没结算的预留转成已用量（ADR 0029 第 4 条：未结算的调用按预留上限计入，宁可多记）。

        租约保证此刻没有别的实例，所以库里残留的预留都来自已经死掉的进程：调用有没有计费未知，按上限算。
        恢复任务的未结算 attempt 在任务注册表里再作废并记月预算，但**不再**重复记日额度（这里已经计入）。
        """
        rows = self._conn.execute("update agent_runtime.usage_daily set tokens = tokens + reserved_tokens, "
                                  "reserved_tokens = 0 where reserved_tokens > 0 "
                                  "returning user_id, day, reserved_tokens").fetchall()
        if rows:
            # 只记条数和总量：额度突然变多时排障用
            log.info("启动时把 %d 条未结算的日额度预留按上限转成用量，共 %d token", len(rows), sum(r[2] for r in rows))

    def usage_used(self, user_id: int, day: date) -> int:
        row = self._conn.execute("select tokens + reserved_tokens from agent_runtime.usage_daily "
                                 "where user_id=%s and day=%s", (user_id, day)).fetchone()
        return int(row[0]) if row else 0

    def usage_reserve(self, user_id: int, day: date, tokens: int, limit: int) -> bool:
        return reserve_usage(self._conn, user_id, day, tokens, limit)

    def usage_settle(self, user_id: int, day: date, reserved: int, actual: int) -> None:
        with self._conn.transaction():
            settle_usage(self._conn, user_id, day, reserved, actual)

    def epoch_of(self, task_id: str) -> int | None:
        return self._epochs.get(task_id)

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
            # 北京时间（固定 +08:00）的今天往前 USAGE_RETENTION_DAYS 天之前的日额度行
            self._conn.execute("delete from agent_runtime.usage_daily where day < "
                               "((now() at time zone 'UTC') + interval '8 hours')::date - %s::int",
                               (USAGE_RETENTION_DAYS,))
            self._conn.execute("update agent_runtime.task_projection set idempotency_hash=null "
                               "where created_at < now()-interval '1 day' and idempotency_hash is not null")
            # checkpoint 只留给「未终态且不超过快照保留期」的任务：终态、到期、任务行已不存在（孤儿）的 thread 一并清掉
            for table in _CHECKPOINT_TABLES:
                self._conn.execute(f"delete from agent_runtime.{table} c where not exists (select 1 from "
                                   "agent_runtime.task_projection p where p.task_id=c.thread_id "
                                   "and p.status in ('queued','running') "
                                   f"and p.created_at >= now() - interval '{SNAPSHOT_RETENTION}')")

    def _delete_threads(self, task_ids: list[str]) -> None:
        """删除任务的 checkpoint thread（等价于 saver 的 adelete_thread，和调用方的事务在同一个连接里）。"""
        if task_ids:
            for table in _CHECKPOINT_TABLES:
                self._conn.execute(f"delete from agent_runtime.{table} where thread_id = any(%s)", (task_ids,))

    def delete_thread(self, task_id: str) -> None:
        self._delete_threads([task_id])

    def drop_pending_writes(self, task_id: str, checkpoint_id: str) -> None:
        """恢复前清掉这个 checkpoint 上挂着的 pending writes：同一步里已经完成的节点结果（含旧的工具结果）不复用。"""
        self._conn.execute("delete from agent_runtime.checkpoint_writes where thread_id=%s and checkpoint_id=%s",
                           (task_id, checkpoint_id))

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
                               "idempotency_hash,snapshot,grant_id,grant_not_after,deadline_at,fingerprint,"
                               "username,is_admin) "
                               "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,to_timestamp(%s),to_timestamp(%s),%s,%s,%s)",
                               (task.id, task.user_id, task.conversation_id, self.owner_id, task.status,
                                fingerprint, key, Jsonb(task.snapshot()), task._grant_id, task._grant_not_after,
                                task._deadline_at, task._fingerprint,
                                task._user.username if task._user is not None else None,
                                task._user.admin if task._user is not None else False))
            self.append(task.id, "user.message", {"text": task.message, "user_id": task.user_id,
                                                 "conversation_id": task.conversation_id,
                                                 "created_at": task.created_at}, source="user")
        self._epochs[task.id] = 1
        return None

    def append(self, task_id: str, kind: str, payload: dict[str, Any], *, source: str,
               snapshot: dict | None = None, replace: bool = False) -> None:
        """追加一条事件（可同时更新投影）。本进程持有 epoch 的任务，写入都带 epoch 条件：
        条件不满足说明新实例已经接管，抛 EpochLost，调用方必须停止执行。
        进入终态的同一事务里删除任务的 checkpoint thread。replace 只给 turn.completed 用：重复写覆盖旧的。"""
        epoch = self._epochs.get(task_id)
        with self._conn.transaction():
            row = self._conn.execute("update agent_runtime.task_projection set event_seq=event_seq+1 "
                                     "where task_id=%s and (%s::bigint is null or epoch=%s) returning event_seq",
                                     (task_id, epoch, epoch)).fetchone()
            if row is None:
                if epoch is not None and self.task_exists(task_id):
                    raise EpochLost(task_id)
                raise RuntimeError("交互记录已删除，不能继续追加")
            if replace:
                # 运行账号没有事件表的 UPDATE 权限：覆盖 = 先删后插（同一事务）
                self._conn.execute("delete from agent_runtime.turn_event where task_id=%s and kind=%s",
                                   (task_id, kind))
            self._conn.execute("insert into agent_runtime.turn_event (task_id,seq,kind,source,payload,expires_at) "
                               "values (%s,%s,%s,%s,%s,now()+(%s * interval '1 day'))",
                               (task_id, row[0], kind, source, Jsonb(payload),
                                policy(source).retention_days if kind in ("tool.result", "retrieval.hit") else 14))
            if snapshot is not None:
                self._conn.execute("update agent_runtime.task_projection set status=%s,snapshot=%s where task_id=%s",
                                   (snapshot["status"], Jsonb(snapshot), task_id))
                if snapshot["status"] in TERMINAL_STATUSES:
                    self._delete_threads([task_id])
        if kind == "attempt_open":
            self._last_attempt[task_id] = payload["attempt_id"]
        if snapshot is not None and snapshot["status"] in TERMINAL_STATUSES:
            self._epochs.pop(task_id, None)
            self._last_attempt.pop(task_id, None)

    def append_final(self, task_id: str, event: dict[str, Any], *, source: str, snapshot: dict) -> bool:
        """追加终结事件（done/error）：流事件和 `final` 在同一事务里写，`(task_id,'final')` 唯一约束保证
        只有一条。已经有 final（重复收尾）时整笔回滚并返回 False，不是错误。"""
        try:
            with self._conn.transaction():
                self.append(task_id, "stream.event", event, source=source, snapshot=snapshot)
                self.append(task_id, "final", event, source=source)
        except psycopg.errors.UniqueViolation:
            return False
        return True

    def checkpoint_committed(self, task_id: str, checkpoint_id: str) -> None:
        """saver 写完一个 checkpoint 之后记一条引用（带 epoch 校验）。恢复只信任被引用的 checkpoint。"""
        self.append(task_id, "checkpoint_committed",
                    {"checkpoint_id": checkpoint_id, "epoch": self._epochs.get(task_id),
                     "attempt": current_attempt.get() or self._last_attempt.get(task_id)}, source="system")

    def set_cancel_requested(self, task_id: str) -> None:
        """取消标志落库：停机期间收到的取消在启动时生效为 cancelled。"""
        self._conn.execute("update agent_runtime.task_projection set cancel_requested=true where task_id=%s",
                           (task_id,))

    def recovery_rows(self) -> list[dict]:
        """启动时扫描的未终态任务。"""
        rows = self._conn.execute(
            "select task_id,user_id,conversation_id,status,epoch,recover_count,cancel_requested,"
            "extract(epoch from deadline_at),fingerprint,username,is_admin,grant_id,"
            "extract(epoch from grant_not_after),extract(epoch from created_at) "
            "from agent_runtime.task_projection where status in ('queued','running') order by created_at,task_id"
        ).fetchall()
        keys = ("task_id", "user_id", "conversation_id", "status", "epoch", "recover_count", "cancel_requested",
                "deadline_at", "fingerprint", "username", "is_admin", "grant_id", "grant_not_after", "created_at")
        return [{k: (float(v) if k in ("deadline_at", "grant_not_after", "created_at") and v is not None else v)
                 for k, v in zip(keys, row, strict=True)} for row in rows]

    def recovery_view(self, task_id: str) -> dict:
        """从事件日志里读恢复判定需要的事实：原始输入、终态、被引用的 checkpoint（新的在前）、
        未结算的 attempt、有请求没有结果的写工具调用。"""
        rows = self._conn.execute(
            "select kind,payload,seq from agent_runtime.turn_event where task_id=%s and kind in "
            "('user.message','final','checkpoint_committed','attempt_open','attempt_close',"
            "'tool_write_requested','tool_write_result') order by seq", (task_id,)).fetchall()
        view: dict[str, Any] = {"text": None, "final": None, "checkpoints": [], "open_attempts": [],
                                "write_in_doubt": [], "checkpoint_seq": {}, "write_request_seqs": []}
        opened: dict[str, dict] = {}
        writes: dict[str, dict] = {}
        for kind, payload, seq in rows:
            if kind == "user.message":
                view["text"] = payload.get("text")
            elif kind == "final":
                view["final"] = payload
            elif kind == "checkpoint_committed":
                view["checkpoints"].append(payload["checkpoint_id"])
                view["checkpoint_seq"][payload["checkpoint_id"]] = seq
            elif kind == "attempt_open":
                opened[payload["attempt_id"]] = payload
            elif kind == "attempt_close":
                opened.pop(payload["attempt_id"], None)
            elif kind == "tool_write_requested":
                writes[payload["call_id"]] = payload
                view["write_request_seqs"].append(seq)
            elif kind == "tool_write_result":
                writes.pop(payload["call_id"], None)
        view["checkpoints"].reverse()
        view["open_attempts"] = list(opened.values())
        view["write_in_doubt"] = list(writes.values())
        return view

    def mark_recovered(self, task_id: str, from_checkpoint_id: str | None) -> int:
        """恢复开始：recover_count +1 并记 task_recovered 事件（带 epoch 校验）。返回新的次数。"""
        with self._conn.transaction():
            count = self._conn.execute("update agent_runtime.task_projection set recover_count=recover_count+1 "
                                       "where task_id=%s returning recover_count", (task_id,)).fetchone()[0]
            self.append(task_id, "task_recovered", {"epoch": self._epochs.get(task_id),
                                                    "from_checkpoint_id": from_checkpoint_id,
                                                    "recover_count": count}, source="system")
        return count

    def settled_since(self, since: float) -> list[tuple[str, dict]]:
        """某个时刻之后写下的 attempt_close（含用量的），给月预算启动对账用。"""
        return [(row[0], row[1]) for row in self._conn.execute(
            "select e.task_id,e.payload from agent_runtime.turn_event e where e.kind='attempt_close' "
            "and e.created_at >= to_timestamp(%s) and e.payload ? 'usage' order by e.created_at,e.seq",
            (since,)).fetchall()]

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
        active = _active_turn.get()
        # 恢复后重新生成的任务自己的 turn.completed（上一次生成留下的）不能进它自己的历史
        # total 是窗口函数，在 limit 之前算：会话里可见的全部轮数，用来定出最近几轮的绝对轮次。
        # 和 turn_index() 每轮已经做的 count(*) 是同一个范围，不多扫数据。
        # 可见轮数不是严格单调的：超过 14 天的 turn.completed 过期后 total 变小，块边界跟着平移一次，
        # 那一轮历史前缀缓存不中（可能把刚丢掉的一轮重新带上）。只影响缓存，不影响历史内容的正确性；
        # 会话跨了保留期才会遇到，没有为此单独存一个只增不减的轮次号。
        rows = self._conn.execute("select e.payload, count(*) over () from agent_runtime.turn_event e "
                                  "join agent_runtime.task_projection t using(task_id) where t.user_id=%s "
                                  "and t.conversation_id=%s and e.kind='turn.completed' and e.expires_at>now() "
                                  "and t.expires_at>now() and t.task_id<>%s "
                                  "order by t.created_at desc,t.task_id desc limit %s",
                                  (user_id, conversation_id, active[1] if active else "",
                                   HISTORY_MAX_TURNS)).fetchall()
        turns: list[tuple[Message, Message]] = []
        for payload, _ in reversed(rows):
            sources = tuple(payload.get("sources", ()))
            answer = payload["answer"] if answer_policy(sources).retain_context else EXTERNAL_ANSWER_PLACEHOLDER
            calls = tuple((call[0], call[1]) for call in payload.get("tool_calls", ()))
            turns.append((Message("user", payload["user"]), Message("assistant", answer, sources, calls)))
        total = rows[0][1] if rows else 0
        # 起点按块移动，保持请求前缀稳定（app/history_window.py）
        return stable_window(turns, total - len(turns), max_chars=max_chars)

    def turn_index(self, user_id: int, conversation_id: str) -> int:
        active = _active_turn.get()
        return self._conn.execute("select count(*) from agent_runtime.turn_event e "
                                  "join agent_runtime.task_projection t using(task_id) where t.user_id=%s "
                                  "and t.conversation_id=%s and e.kind='turn.completed' and e.expires_at>now() "
                                  "and t.expires_at>now() and t.task_id<>%s",
                                  (user_id, conversation_id, active[1] if active else "")).fetchone()[0] + 1

    def append_turn(self, user_id: int, conversation_id: str, user_text: str, answer: str, *,
                    sources: tuple[str, ...] = (), tool_calls: tuple[tuple[str, bool], ...] = ()) -> None:
        active = _active_turn.get()
        if active is not None:
            self.append(active[1], "turn.completed", {"user": user_text, "answer": answer,
                        "sources": list(sources), "tool_calls": list(tool_calls)}, source="user", replace=True)

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex

    def delete(self, user_id: int, conversation_id: str) -> bool:
        # 调用方必须先取消会话里的活动任务并等待结束，避免删除后重新写回。
        with self._conn.transaction():
            ids = [row[0] for row in self._conn.execute(
                "select task_id from agent_runtime.task_projection where user_id=%s and conversation_id=%s",
                (user_id, conversation_id)).fetchall()]
            self._delete_threads(ids)
            return self._conn.execute("delete from agent_runtime.task_projection where user_id=%s "
                                      "and conversation_id=%s", (user_id, conversation_id)).rowcount > 0
