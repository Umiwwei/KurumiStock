"""长期记忆接入对话（P3 的 T3，docs/agent/p3-memory-plan.md D2/D3/D4/D6/D7、§3.3、§4.3）。

``MEMORY_ENABLED=true`` 时由 app/main.py 构造，交给 TurnRunner；关闭时 TurnRunner 拿到的是 None，
不调记忆接口、提示词不变。

- 每轮开始前 ``load``：读 ``get_memories``（服务接口，不是模型工具），由 app/memory_context.py 排成一条
  system 消息注入。读失败只记 warning，本轮按没有记忆继续。
- 每轮结束后 ``schedule``：TurnRunner 在 ``done`` 发出之后调用，抽取在后台任务里做，不阻塞、不改变事件流。
  流程是重新读一次记忆（拿到最新的 ID）→ 用户关闭记忆或没看过说明就跳过（D4）→ 回答脱敏（D7）→
  ``extract`` → ``filter_extraction``（§3.3）→ ``write_memories``（每轮一个 Idempotency-Key）。
  抽取调用走 BudgetedModel，计入月度预算。任何一步失败只记 warning，不记原文。
- 同一个用户的抽取按顺序做：后一轮的抽取先等前一轮写完，免得拿着旧的记忆列表去改、删。
  下一轮开始前的 ``load`` 也先等这个用户还没做完的抽取（最多 ``timeout_s``），这样刚说的「记住……」
  在下一轮就能用上。

日志和追踪里只有条数、ID 和原因，没有记忆原文、用户消息和回答（§3.3 第 5 条）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from .auth import CurrentUser
from .contract.generated import (
    SERVICE_OPERATIONS,
    MemorySnapshot,
    MemoryUpsert,
    MemoryWriteRequest,
    MemoryWriteResult,
)
from .kurumi.client import KurumiApiError, KurumiClient
from .memory_extract import ExistingMemory, Extraction, ExtractionError, extract, filter_extraction, redact_answer
from .metrics import model_operation
from .model import ChatModel
from .prompts import Prompt

log = logging.getLogger(__name__)

# 写接口的会话 ID 格式（契约 MemoryWriteRequest.conversationId）；不符合时不传，只是少了追溯信息
_CONVERSATION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# 工具结果里的股票名称字段（契约里统一叫 stockName），回答脱敏时要换成占位符（D7）
_STOCK_NAME_KEY = "stockName"


def stock_names(tool_contents: Iterable[str]) -> set[str]:
    """从本轮工具结果（JSON 文本）里收集出现过的股票名称。解析不了的结果跳过。"""
    names: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key == _STOCK_NAME_KEY and isinstance(item, str) and item.strip():
                    names.add(item.strip())
                else:
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for content in tool_contents:
        try:
            walk(json.loads(content))
        except (ValueError, TypeError):
            continue
    return names


def to_existing(snapshot: MemorySnapshot) -> list[ExistingMemory]:
    """接口里的记忆 → 抽取器的输入。ID 在接口里是 int64，抽取器那边是字符串。"""
    return [ExistingMemory(id=str(m.id), kind=m.kind, profile_key=m.profileKey, content=m.content, source=m.source)
            for m in snapshot.items]


def to_write_request(extraction: Extraction, conversation_id: str | None) -> MemoryWriteRequest:
    """过滤后的抽取结果 → 写接口的请求体。ID 已经由 filter_extraction 限定在现有记忆里，都能转成整数。"""
    upserts = [MemoryUpsert(kind=u.kind, profileKey=u.profile_key, content=u.content, source=u.source,
                            id=int(u.id) if u.id is not None else None)
               for u in extraction.upserts]
    cid = conversation_id if conversation_id and _CONVERSATION_ID.match(conversation_id) else None
    return MemoryWriteRequest(upserts=upserts, deletes=[int(d) for d in extraction.deletes], conversationId=cid)


@dataclass
class MemoryService:
    client: KurumiClient
    # 抽取用的模型：app/main.py 传进来的是 BudgetedModel，抽取的花费计入月度预算
    model: ChatModel
    # 抽取提示词 memory_extract
    prompt: Prompt
    timeout_s: float = 15.0
    # 每个用户最近一次还没做完的抽取
    _pending: dict[int, asyncio.Task[None]] = field(default_factory=dict, init=False, repr=False)
    # 全部还在跑的抽取：保持引用，免得任务被垃圾回收；关闭服务时取消
    _tasks: set[asyncio.Task[None]] = field(default_factory=set, init=False, repr=False)

    async def load(self, user: CurrentUser, *, deadline: float | None = None) -> MemorySnapshot | None:
        """每轮开始前读记忆。先等这个用户上一轮的抽取（最多 timeout_s，配置了本轮墙钟预算时不超过剩余预算的
        一半，留给回答）；读失败返回 None，本轮不注入。"""
        wait = self.timeout_s
        if deadline is not None:
            wait = min(wait, max(0.0, (deadline - time.monotonic()) / 2))
        await self.wait_idle(user.user_id, timeout=wait)
        try:
            return await self._get(user)
        except (KurumiApiError, ValidationError) as e:
            log.warning("读取长期记忆失败，本轮不注入: %s", _reason(e))
            return None

    async def wait_idle(self, user_id: int, *, timeout: float | None = None) -> None:
        """等这个用户还没做完的抽取，最多 timeout（默认 timeout_s）。不取消它：抽取自己有超时。"""
        task = self._pending.get(user_id)
        if task is None or task.done():
            return
        limit = self.timeout_s if timeout is None else timeout
        if limit > 0:
            await asyncio.wait({task}, timeout=limit)

    def schedule(self, user: CurrentUser, conversation_id: str, user_message: str, answer: str,
                 entity_names: Iterable[str]) -> None:
        """在后台抽取这一轮。调用方已经发出 done；这里只建任务，立刻返回。"""
        previous = self._pending.get(user.user_id)
        task = asyncio.create_task(
            self._run(previous, user, conversation_id, user_message, answer, set(entity_names)),
            name=f"memory-extract-{user.user_id}")
        self._pending[user.user_id] = task
        self._tasks.add(task)
        task.add_done_callback(lambda t: self._finished(user.user_id, t))

    def _finished(self, user_id: int, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if self._pending.get(user_id) is task:
            del self._pending[user_id]

    async def aclose(self) -> None:
        """服务关闭：取消还没做完的抽取。少记一轮只是少记，不影响已有记忆。"""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, previous: asyncio.Task[None] | None, user: CurrentUser, conversation_id: str,
                   user_message: str, answer: str, entity_names: set[str]) -> None:
        if previous is not None and not previous.done():
            # 最多等 timeout_s：连着好几轮排队时等待不叠加，每个任务的寿命不超过 2 × timeout_s。
            # 前一轮失败也不影响这一轮；万一还没结束，两轮各自读写，Java 按 ID 和内容哈希兜底
            await asyncio.wait({previous}, timeout=self.timeout_s)
        try:
            async with asyncio.timeout(self.timeout_s):
                await self._extract_and_write(user, conversation_id, user_message, answer, entity_names)
        except TimeoutError:
            log.warning("长期记忆抽取超过 %.1fs，本轮不保存", self.timeout_s)
        except ExtractionError as e:
            log.warning("长期记忆抽取失败，本轮不保存: %s", e)
        except (KurumiApiError, ValidationError) as e:
            log.warning("长期记忆读写失败，本轮不保存: %s", _reason(e))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — 抽取是附加功能，任何错误都不能影响对话；不带异常消息，里面可能有原文
            log.warning("长期记忆抽取出错，本轮不保存: %s", type(e).__name__)

    async def _extract_and_write(self, user: CurrentUser, conversation_id: str, user_message: str, answer: str,
                                 entity_names: set[str]) -> None:
        # 重新读一次：拿到前一轮刚写进去的 ID，也确认用户这期间没有关掉记忆
        snapshot = await self._get(user)
        if not (snapshot.enabled and snapshot.noticeAcknowledged):
            return
        existing = to_existing(snapshot)
        with model_operation("memory_extract"):
            result = await extract(self.model, self.prompt.text, user_message, redact_answer(answer, entity_names),
                                   existing)
        filtered = filter_extraction(result.extraction, existing)
        if filtered.dropped:
            # 只记原因的计数，不记被丢掉的内容（§3.3）
            log.warning("长期记忆保存前过滤丢弃 %d 条: %s", len(filtered.dropped),
                        dict(Counter(d.reason for d in filtered.dropped)))
        if not (filtered.extraction.upserts or filtered.extraction.deletes):
            return
        op = SERVICE_OPERATIONS["write_memories"]
        # 每轮一个幂等键；客户端重试时用同一个请求，键不变
        args = op.args.model_validate({"Idempotency-Key": uuid.uuid4().hex})
        written = await self.client.call("write_memories", args, user.bearer,
                                         to_write_request(filtered.extraction, conversation_id))
        data = written.data
        assert isinstance(data, MemoryWriteResult)
        log.info("长期记忆已保存: written=%s deleted=%s evicted=%s ignored=%s",
                 [m.id for m in data.written], data.deleted, data.evicted, data.ignored)

    async def _get(self, user: CurrentUser) -> MemorySnapshot:
        op = SERVICE_OPERATIONS["get_memories"]
        result = await self.client.call("get_memories", op.args(), user.bearer)
        assert isinstance(result.data, MemorySnapshot)
        return result.data


def _reason(e: Exception) -> str:
    """失败原因：错误码或异常类型，不带响应体和校验错误里的输入值。"""
    if isinstance(e, KurumiApiError):
        return f"{e.code} (status={e.status})"
    return type(e).__name__
