"""LangGraph checkpoint 的装配（ADR 0029 第 3 条）。

- 锁定版本的 `AsyncPostgresSaver`，表在 `agent_runtime` schema。saver 的 `setup()`（含
  `CREATE INDEX CONCURRENTLY`）只由 `python -m app.journal_migrate` 在迁移账号下执行；运行账号只有 DML 权限，
  这里**不**调用 setup，启动时只校验版本，不一致就拒绝启动。
- 序列化用显式类型允许列表，禁止 pickle 回退。LangGraph 对允许列表之外的类型默认「放行并警告」或
  「返回原始数据」，都不是我们要的：这里让它们直接失败（`CheckpointUntrusted`），调用方把这个 checkpoint
  当作不可用，任务按判定顺序标 `interrupted`，而不是放宽列表。
- 事件日志才是权威：每次 `put` 之后调用 `on_committed`，由它在带 epoch 校验的事务里追加
  `checkpoint_committed` 事件。恢复只信任被事件引用的 checkpoint，并按 checkpoint_id 精确加载。
"""

from __future__ import annotations

import contextvars
import importlib.metadata
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.postgres.base import BasePostgresSaver
from langgraph.checkpoint.serde.event_hooks import register_serde_event_listener
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.rows import dict_row

log = logging.getLogger(__name__)

# 精确锁定的版本（pyproject 里用 == 固定，uv.lock 同步）。升级任何一个都要重新跑恢复测试
# （agent/tests/test_app_recovery.py），并同步这里和 pyproject；启动时校验已安装的版本与这里一致。
PINNED_VERSIONS = {
    "langgraph": "1.2.19",
    "langgraph-checkpoint": "4.3.1",
    "langgraph-checkpoint-postgres": "3.2.1",
}
# 状态里实际用到的非基础类型。消息、工具调用记录都是 dict/list/str，不在这里。
STATE_ALLOWLIST: tuple[tuple[str, str], ...] = (("app.model", "ModelUsage"),)
# 我们只会写出这几种类型标记；json、pickle 等任何其他标记都视为不可信
_ACCEPTED_TYPES = frozenset({"null", "bytes", "bytearray", "msgpack"})
SEARCH_PATH_OPTIONS = "-c search_path=agent_runtime"
# 抢不到锁或网络卡住时不能无限等：和 journal 的连接保持同一量级
_SAVER_OPTIONS = SEARCH_PATH_OPTIONS + " -c statement_timeout=10000 -c lock_timeout=5000"


class CheckpointUntrusted(Exception):
    """checkpoint 里有允许列表之外的类型或不接受的序列化格式：这个 checkpoint 不可用。"""


class CheckpointVersionMismatch(RuntimeError):
    """已安装的 LangGraph 包版本，或库里 saver 表的迁移版本，与锁定的不一致。"""


_blocked: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("serde_blocked", default=None)


def _listener(event: dict[str, Any]) -> None:
    sink = _blocked.get()
    if sink is not None and str(event.get("kind", "")).endswith("blocked"):
        sink.append(f"{event.get('module')}.{event.get('name')}")


_unregister: Callable[[], None] | None = None


def _ensure_listener() -> None:
    global _unregister
    if _unregister is None:
        _unregister = register_serde_event_listener(_listener)


class StrictSerde(JsonPlusSerializer):
    """显式类型允许列表 + 禁止 pickle 回退；允许列表之外的类型反序列化时抛 CheckpointUntrusted。"""

    def __init__(self, extra_allowed: tuple[tuple[str, str], ...] = ()) -> None:
        super().__init__(pickle_fallback=False, allowed_msgpack_modules=(*STATE_ALLOWLIST, *extra_allowed))
        _ensure_listener()

    def loads_typed(self, data: tuple[str, bytes]) -> Any:
        if data[0] not in _ACCEPTED_TYPES:
            raise CheckpointUntrusted(f"不接受的序列化格式：{data[0]}")
        sink: list[str] = []
        token = _blocked.set(sink)
        try:
            value = super().loads_typed(data)
        finally:
            _blocked.reset(token)
        if sink:
            raise CheckpointUntrusted("checkpoint 含有允许列表之外的类型：" + ", ".join(sorted(set(sink))))
        return value

    def with_msgpack_allowlist(self, extra_allowlist):  # type: ignore[override]
        """LangGraph 编译时会按状态模式追加允许项；这里只接受我们自己的列表，不让它放宽。"""
        return self


CommittedHook = Callable[[str, str], Awaitable[None]]


class JournalingSaver(AsyncPostgresSaver):
    """每次 put 成功之后通知 on_committed(thread_id, checkpoint_id)，由它写 `checkpoint_committed` 事件。

    on_committed 抛错（例如 epoch 已被新实例取走）时，put 的调用方（状态图）随之失败，任务停止执行。
    """

    on_committed: CommittedHook | None = None

    async def aput(self, config, checkpoint, metadata, new_versions):
        result = await super().aput(config, checkpoint, metadata, new_versions)
        hook = self.on_committed
        if hook is not None:
            await hook(result["configurable"]["thread_id"], result["configurable"]["checkpoint_id"])
        return result


def expected_saver_version() -> int:
    """锁定的 langgraph-checkpoint-postgres 带的 saver 迁移的最大版本号（setup 之后 checkpoint_migrations 里的值）。"""
    return len(BasePostgresSaver.MIGRATIONS) - 1


def check_package_versions() -> None:
    for package, expected in PINNED_VERSIONS.items():
        installed = importlib.metadata.version(package)
        if installed != expected:
            raise CheckpointVersionMismatch(
                f"{package} 已安装 {installed}，代码锁定 {expected}；升级须重跑恢复测试并同步锁定值")


def check_saver_schema(conn: psycopg.Connection) -> None:
    """启动校验：saver 表的迁移版本必须正好是锁定版本期望的。不自动升级，也不建表。"""
    try:
        row = conn.execute("select max(v) from agent_runtime.checkpoint_migrations").fetchone()
    except psycopg.errors.UndefinedTable:
        row = None
    if row is None or row[0] != expected_saver_version():
        raise CheckpointVersionMismatch(
            "checkpoint 表版本与锁定的 langgraph-checkpoint-postgres 不一致，请先运行 app.journal_migrate")


async def open_saver(url: str) -> JournalingSaver:
    """运行账号连接。不调用 setup()：建表只能由迁移账号执行。"""
    check_package_versions()
    conn = await psycopg.AsyncConnection.connect(url, autocommit=True, prepare_threshold=0, row_factory=dict_row,
                                                 options=_SAVER_OPTIONS, connect_timeout=5)
    return JournalingSaver(conn, serde=StrictSerde())


def setup_saver(url: str) -> None:
    """迁移账号执行：创建/升级 saver 表。自动提交连接（含 CREATE INDEX CONCURRENTLY），不进事务脚本。"""
    from langgraph.checkpoint.postgres import PostgresSaver

    # 迁移用的包版本也必须是锁定的：否则会按另一个版本建出运行时不接受的表
    check_package_versions()
    with psycopg.connect(url, autocommit=True, row_factory=dict_row, options=SEARCH_PATH_OPTIONS) as conn:
        conn.execute("select pg_advisory_lock(642912409)")
        try:
            PostgresSaver(conn).setup()
        finally:
            conn.execute("select pg_advisory_unlock(642912409)")
