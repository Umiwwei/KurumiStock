"""会话历史截断窗口（app/history_window.py）：起点按块移动，请求前缀跨轮稳定。"""

import random
from dataclasses import dataclass

import pytest

from app.history_window import stable_window


@dataclass(frozen=True)
class M:
    content: str


def conversation(n: int, size: int = 10) -> list[tuple[M, M]]:
    return [(M(f"q{i}".ljust(size)), M(f"a{i}".ljust(size))) for i in range(n)]


def recent(turns, max_turns=10):
    """模拟存储层：只取最近 max_turns 轮，返回 (轮次列表, 第一轮的绝对轮次)。"""
    kept = turns[-max_turns:]
    return kept, len(turns) - len(kept)


def sliding(turns, max_turns, max_chars):
    """原来的滑动窗口，作对照。"""
    messages = [m for turn in turns[-max_turns:] for m in turn]
    if max_chars is not None:
        while len(messages) > 2 and sum(len(m.content) for m in messages) > max_chars:
            del messages[:2]
    return messages


def prefix_breaks(windows) -> int:
    """相邻两轮里，上一轮的历史不是这一轮历史前缀的次数（= 历史缓存整段不中的次数）。"""
    return sum(prev != cur[:len(prev)] for prev, cur in zip(windows, windows[1:], strict=False))


def test_short_conversation_keeps_everything():
    turns = conversation(3)
    assert stable_window(*recent(turns)) == [m for turn in turns for m in turn]
    assert stable_window([], 0) == []


def test_turn_cap_moves_start_in_blocks():
    windows = [stable_window(*recent(conversation(n))) for n in range(1, 31)]
    for n, window in enumerate(windows, start=1):
        assert 2 <= len(window) <= 20
        assert window[-1].content.strip() == f"a{n - 1}"  # 最后一轮始终保留
    # 第 11、16、21、26 轮起点各跳一次块；滑动窗口从第 11 轮起每轮都变
    assert prefix_breaks(windows) == 4
    assert prefix_breaks([sliding(conversation(n), 10, None) for n in range(1, 31)]) == 20
    # 起点对齐到 5 的整数倍
    assert windows[10][0].content.strip() == "q5" and windows[15][0].content.strip() == "q10"


def test_char_budget_drops_whole_blocks_and_keeps_prefix_stable():
    # 每轮 20 字、预算 130 字：最多 6 轮。滑动窗口第 7 轮起每轮都变，按块截断只在跨块时变
    windows = [stable_window(*recent(conversation(n)), max_chars=130) for n in range(1, 31)]
    assert all(sum(len(m.content) for m in w) <= 130 for w in windows)
    assert all(w[-1].content.strip() == f"a{n - 1}" for n, w in enumerate(windows, start=1))
    assert prefix_breaks(windows) <= 6
    assert prefix_breaks([sliding(conversation(n), 10, 130) for n in range(1, 31)]) >= 20


def test_last_block_over_budget_falls_back_to_dropping_turn_by_turn():
    turns = [*conversation(4), (M("长问题"), M("长" * 200))]
    assert [m.content for m in stable_window(*recent(turns), max_chars=50)] == ["长问题", "长" * 200]


def test_long_turns_drop_inside_the_last_block_even_when_each_turn_fits():
    # 每轮 100 字、预算 450 字：单轮都不超，但一整块（5 轮 500 字）合计超了。
    # 块填满的那一轮在块里逐轮丢（剩 4 轮），下一轮起点跳到新块（剩 1 轮）：每 5 轮打断 2 次
    windows = [stable_window(*recent(conversation(n, size=50)), max_chars=450) for n in range(1, 31)]
    assert [len(w) // 2 for w in windows] == [1, 2, 3, 4, 4] * 6
    assert prefix_breaks(windows) == 11
    # 滑动窗口一直保留 4 轮，但第 5 轮起每轮都打断
    slide = [sliding(conversation(n, size=50), 10, 450) for n in range(1, 31)]
    assert all(len(w) == 8 for w in slide[4:]) and prefix_breaks(slide) == 26


def test_step_one_matches_the_old_sliding_window():
    rng = random.Random(20261123)
    for _ in range(200):
        turns = [(M("q" * rng.randint(1, 40)), M("a" * rng.randint(1, 80))) for _ in range(rng.randint(1, 25))]
        budget = rng.choice([None, 50, 120, 400])
        assert stable_window(*recent(turns), max_chars=budget, step=1) == sliding(turns, 10, budget)


def test_start_never_moves_backwards():
    rng = random.Random(7)
    turns: list[tuple[M, M]] = []
    previous_start = 0
    for _ in range(60):
        turns.append((M("q" * rng.randint(1, 60)), M("a" * rng.randint(1, 600))))
        window = stable_window(*recent(turns), max_chars=1600)
        start = len(turns) - len(window) // 2
        assert start >= previous_start
        previous_start = start


def test_fewer_turns_than_the_cap_never_returns_empty():
    # 调用方只给了最后 2 轮（第一轮的绝对轮次是 12）：起点对齐会越过最后一轮时退回 turns[0]
    turns = conversation(2)
    assert stable_window(turns, 12, max_turns=10, step=5) == [m for turn in turns for m in turn]


@pytest.mark.parametrize("kwargs", [{"max_turns": 0}, {"step": 0}, {"step": 11}])
def test_invalid_parameters(kwargs):
    with pytest.raises(ValueError):
        stable_window(conversation(1), 0, **kwargs)
