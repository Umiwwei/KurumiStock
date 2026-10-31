"""会话记忆：只存会话内容（用户说的话和助手的最终回答），不存业务数据。

- 工具调用和工具结果（持仓、余额、行情）只在当轮使用，不进记忆，下一轮要重新查（docs/agent/design.md「设计原则」）；
- 会话按 (userId, conversationId) 存取，userId 来自 JWT，拿到别人的 conversationId 也读不到内容；
- P1 存在进程内存里，闲置超时或超出条数就丢弃；服务重启后会话清空。多实例部署时换成共享存储（接口不变）。
"""

from __future__ import annotations

import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

Role = Literal["user", "assistant"]


@dataclass(frozen=True)
class Message:
    role: Role
    content: str


@dataclass
class _Conversation:
    messages: list[Message] = field(default_factory=list)
    touched: float = 0.0


class ConversationStore:
    def __init__(self, *, max_messages: int = 20, idle_ttl_s: float = 2 * 3600, max_per_user: int = 20,
                 clock: Callable[[], float] = time.monotonic):
        self._max_messages = max_messages
        self._idle_ttl_s = idle_ttl_s
        self._max_per_user = max_per_user
        self._clock = clock
        # userId → (conversationId → 会话)，按最近使用排序
        self._data: dict[int, OrderedDict[str, _Conversation]] = {}

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex

    def _user(self, user_id: int) -> OrderedDict[str, _Conversation]:
        convs = self._data.setdefault(user_id, OrderedDict())
        now = self._clock()
        for cid in [cid for cid, c in convs.items() if now - c.touched > self._idle_ttl_s]:
            del convs[cid]
        return convs

    def history(self, user_id: int, conversation_id: str) -> list[Message]:
        conv = self._user(user_id).get(conversation_id)
        return list(conv.messages) if conv else []

    def append_turn(self, user_id: int, conversation_id: str, user_text: str, answer: str) -> None:
        """一轮对话正常结束后调用。出错的轮次不写入，免得把半截回答当成上下文。"""
        convs = self._user(user_id)
        conv = convs.pop(conversation_id, None) or _Conversation()
        conv.messages += [Message("user", user_text), Message("assistant", answer)]
        del conv.messages[:-self._max_messages]
        conv.touched = self._clock()
        convs[conversation_id] = conv
        while len(convs) > self._max_per_user:
            convs.popitem(last=False)

    def delete(self, user_id: int, conversation_id: str) -> bool:
        return self._user(user_id).pop(conversation_id, None) is not None
