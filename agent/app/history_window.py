"""会话历史的截断窗口：起点按块移动，不逐轮移动。

供应商的上下文缓存按请求前缀命中。历史每轮都从最早的一轮开始丢的话（滑动窗口），对话一旦超过上限，
系统提示词之后的内容每轮都会变，整段历史每轮都缓存不中。这里把窗口起点限制在 ``step`` 的整数倍
（按会话里的绝对轮次算）：起点不动时历史只是在末尾追加，前缀不变；超限时一次丢掉 ``step`` 轮，
之后再稳定若干轮。代价是平均保留的轮数比滑动窗口少一些。

- 轮数上限：保留的轮数不超过 ``max_turns``。
- 字数预算：给了 ``max_chars`` 时，起点继续按块后移，直到总字数不超过它。
- 最后一轮始终保留：起点按块后移到只剩最后一个块（不超过 ``step`` 轮）时仍超出字数预算，就在这个块里
  逐轮丢。不只是单轮超长的时候：按默认值（约 16000 字、5 轮一块），最近 5 轮合计超过预算（平均每轮
  3200 字以上）就会发生。这时每 5 轮有 2 次缓存不中（滑动窗口是 5 次），但块刚切换时历史只剩 1 轮，
  平均保留的轮数比滑动窗口少得多（tests/test_history_window.py 有例子）。

起点只取决于会话的总轮数和各轮内容，是纯函数，不需要在服务端额外存状态；轮数和内容只增不减时，
起点只会往后移。step=1 时与原来的滑动窗口完全一致。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

# 和 TurnJournal / ConversationStore 原来的默认值一致：最近 10 轮
HISTORY_MAX_TURNS = 10
# 一次丢 5 轮：窗口满了以后每 5 轮才有一次历史前缀缓存不中
HISTORY_DROP_STEP = 5


class _HasContent(Protocol):
    @property
    def content(self) -> str: ...


def _chars(turns: Sequence[Sequence[_HasContent]]) -> int:
    return sum(len(m.content) for turn in turns for m in turn)


def stable_window[T: _HasContent](turns: Sequence[Sequence[T]], first_index: int, *,
                                  max_turns: int = HISTORY_MAX_TURNS, max_chars: int | None = None,
                                  step: int = HISTORY_DROP_STEP) -> list[T]:
    """从最近的若干轮里选出要发给模型的历史，按时间顺序展开成消息列表。

    ``turns`` 是按时间顺序排列的最近若干轮（每轮是一问一答两条消息），应包含最近 ``max_turns`` 轮
    （会话不足 ``max_turns`` 轮时就是全部）；调用方给得更少时，起点退回 ``turns[0]``，不会丢掉全部历史；
    ``first_index`` 是 ``turns[0]`` 在会话里的绝对轮次（从 0 开始），用来把起点对齐到 ``step`` 的整数倍。
    字数按消息的 ``content`` 长度算。
    """
    if max_turns < 1:
        raise ValueError("max_turns 至少为 1")
    if not 1 <= step <= max_turns:
        raise ValueError("step 必须在 1 到 max_turns 之间")
    if not turns:
        return []
    total = first_index + len(turns)
    # 满足轮数上限的最小块边界。turns 含最近 max_turns 轮时，step <= max_turns 保证它不超过最后一轮
    lowest = max(first_index, total - max_turns)
    start = -(-lowest // step) * step
    if start > total - 1:
        start = lowest
    if max_chars is not None:
        while start + step <= total - 1 and _chars(turns[start - first_index:]) > max_chars:
            start += step
    kept = list(turns[start - first_index:])
    if max_chars is not None:
        # 最后一个块本身就超预算：逐轮丢，最后一轮始终保留
        while len(kept) > 1 and _chars(kept) > max_chars:
            del kept[0]
    return [m for turn in kept for m in turn]
