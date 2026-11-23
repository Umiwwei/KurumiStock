"""会话记忆：只存会话内容（用户说的话和助手的最终回答），不存业务数据。

- 工具调用和工具结果（持仓、余额、行情）只在当轮使用，不进记忆，下一轮要重新查（docs/agent/design.md「设计原则」）；
- 会话按 (userId, conversationId) 存取，userId 来自 JWT，拿到别人的 conversationId 也读不到内容；
- ConversationStore 只供显式构造的测试应用使用；正式服务从 TurnJournal 派生历史，保留和删除见 ADR 0024。
"""

from __future__ import annotations

import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from .context_policy import EXTERNAL_ANSWER_PLACEHOLDER, answer_policy
from .history_window import HISTORY_DROP_STEP, HISTORY_MAX_TURNS, stable_window

Role = Literal["user", "assistant"]


@dataclass(frozen=True)
class Message:
    role: Role
    content: str
    sources: tuple[str, ...] = ()
    tool_calls: tuple[tuple[str, bool], ...] = ()


@dataclass
class _Conversation:
    messages: list[Message] = field(default_factory=list)
    touched: float = 0.0
    # 已完成的轮数。messages 只保留最近几轮，不能用它的长度算
    turns: int = 0


class ConversationStore:
    def __init__(self, *, max_turns: int = HISTORY_MAX_TURNS, idle_ttl_s: float = 2 * 3600, max_per_user: int = 20,
                 clock: Callable[[], float] = time.monotonic, drop_step: int = HISTORY_DROP_STEP):
        if max_turns < 1:
            raise ValueError("max_turns 至少为 1")
        if drop_step < 1:
            raise ValueError("drop_step 至少为 1")
        # 历史起点一次后移的轮数（app/history_window.py），不超过 max_turns；1 = 逐轮滑动
        self._drop_step = min(drop_step, max_turns)
        # 按轮（一问一答）保留，裁剪后历史总是从用户消息开始
        self._max_turns = max_turns
        self._max_messages = 2 * max_turns
        self._idle_ttl_s = idle_ttl_s
        self._max_per_user = max_per_user
        self._clock = clock
        # userId → (conversationId → 会话)，按最近使用排序
        self._data: dict[int, OrderedDict[str, _Conversation]] = {}
        self._last_sweep = clock()

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex

    def _expire(self, user_id: int, now: float) -> OrderedDict[str, _Conversation] | None:
        """删掉这个用户闲置超时的会话；一个都不剩时连用户条目一起删掉。"""
        convs = self._data.get(user_id)
        if convs is None:
            return None
        for cid in [cid for cid, c in convs.items() if now - c.touched > self._idle_ttl_s]:
            del convs[cid]
        if not convs:
            del self._data[user_id]
            return None
        return convs

    def _sweep(self, now: float) -> None:
        """定期清理所有用户的闲置会话，不活跃的用户也会被清掉。最多每分钟一次。"""
        if now - self._last_sweep < 60:
            return
        self._last_sweep = now
        for user_id in list(self._data):
            self._expire(user_id, now)

    def history(self, user_id: int, conversation_id: str, max_chars: int | None = None) -> list[Message]:
        """会话历史。给了 max_chars 时，从最早的轮次开始丢，直到总字数不超过它（每轮都会重新发给模型，计入 token）。
        丢的时候按块丢，起点不逐轮移动，见 app/history_window.py。

        最后一轮始终保留：如果单轮（例如 M1 的长回答）本身就超过预算，按整轮丢弃会让上下文里
        只剩更早的问题，甚至空历史；所以字符预算只约束更早的轮次。
        """
        convs = self._expire(user_id, self._clock())
        conv = convs.get(conversation_id) if convs else None
        stored = list(conv.messages) if conv else []
        turns = [(stored[i], stored[i + 1]) for i in range(0, len(stored), 2)]
        # 起点按块移动，保持请求前缀稳定（app/history_window.py）；已完成轮数减去保留的轮数就是第一轮的绝对轮次
        messages = stable_window(turns, (conv.turns if conv else 0) - len(turns), max_turns=self._max_turns,
                                 max_chars=max_chars, step=self._drop_step)
        return [Message(m.role, EXTERNAL_ANSWER_PLACEHOLDER, m.sources, m.tool_calls)
                if m.role == "assistant" and not answer_policy(m.sources).retain_context else m for m in messages]

    def turn_index(self, user_id: int, conversation_id: str) -> int:
        """这一轮是会话的第几轮，从 1 开始。会话过期或服务重启后重新计数。"""
        convs = self._expire(user_id, self._clock())
        conv = convs.get(conversation_id) if convs else None
        return (conv.turns if conv else 0) + 1

    def append_turn(self, user_id: int, conversation_id: str, user_text: str, answer: str, *,
                    sources: tuple[str, ...] = (), tool_calls: tuple[tuple[str, bool], ...] = ()) -> None:
        """一轮对话正常结束后调用。出错的轮次不写入，免得把半截回答当成上下文。"""
        now = self._clock()
        self._sweep(now)
        convs = self._expire(user_id, now)
        if convs is None:
            convs = self._data[user_id] = OrderedDict()
        conv = convs.pop(conversation_id, None) or _Conversation()
        conv.messages += [Message("user", user_text), Message("assistant", answer, sources, tool_calls)]
        del conv.messages[:-self._max_messages]
        conv.turns += 1
        conv.touched = now
        convs[conversation_id] = conv
        while len(convs) > self._max_per_user:
            convs.popitem(last=False)

    def delete(self, user_id: int, conversation_id: str) -> bool:
        convs = self._expire(user_id, self._clock())
        return convs is not None and convs.pop(conversation_id, None) is not None
