from app.memory import ConversationStore, Message


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_conversations_are_per_user():
    store = ConversationStore()
    store.append_turn(1001, "c1", "问", "答")
    assert store.history(1001, "c1") == [Message("user", "问"), Message("assistant", "答")]
    assert store.history(1002, "c1") == []


def test_keeps_only_the_latest_turns():
    store = ConversationStore(max_turns=2, drop_step=1)
    for i in range(3):
        store.append_turn(1, "c", f"q{i}", f"a{i}")
    assert [m.content for m in store.history(1, "c")] == ["q1", "a1", "q2", "a2"]


def test_idle_conversations_expire():
    clock = Clock()
    store = ConversationStore(idle_ttl_s=60, clock=clock)
    store.append_turn(1, "c", "q", "a")
    clock.now = 61
    assert store.history(1, "c") == []


def test_oldest_conversation_is_dropped_beyond_per_user_limit():
    store = ConversationStore(max_per_user=2)
    for cid in ("a", "b", "c"):
        store.append_turn(1, cid, "q", "a")
    assert store.history(1, "a") == [] and store.history(1, "c")


def test_delete():
    store = ConversationStore()
    store.append_turn(1, "c", "q", "a")
    assert store.delete(1, "c") and store.history(1, "c") == []
    assert not store.delete(2, "c")


def test_reads_do_not_create_entries_and_idle_users_are_swept():
    clock = Clock()
    store = ConversationStore(idle_ttl_s=60, clock=clock)
    store.history(7, "x")
    store.delete(8, "x")
    assert store._data == {}
    store.append_turn(1, "c", "q", "a")
    clock.now = 120
    store.append_turn(2, "c", "q", "a")  # 用户 1 再也没来过，也会被清理
    assert list(store._data) == [2]


def test_max_turns_must_be_positive():
    import pytest

    with pytest.raises(ValueError):
        ConversationStore(max_turns=0)
    # drop_step 在构造时就校验，不要等到第一次读历史才报错
    with pytest.raises(ValueError):
        ConversationStore(drop_step=0)


def test_history_char_budget_drops_oldest_turns():
    store = ConversationStore()
    store.append_turn(1, "c", "a" * 10, "b" * 10)
    store.append_turn(1, "c", "c" * 5, "d" * 5)
    assert [m.content for m in store.history(1, "c", max_chars=15)] == ["c" * 5, "d" * 5]
    assert len(store.history(1, "c")) == 4


def test_history_budget_keeps_the_latest_turn_even_if_it_alone_exceeds():
    # M1 的长回答可能单轮就超过字符预算；整轮丢掉会让上下文只剩空历史
    store = ConversationStore()
    store.append_turn(1, "c", "旧问题", "旧回答")
    store.append_turn(1, "c", "新问题", "长" * 200)
    assert [m.content for m in store.history(1, "c", max_chars=50)] == ["新问题", "长" * 200]


def test_history_start_moves_in_blocks_once_the_turn_cap_is_reached():
    # 默认保留 10 轮、5 轮一块：第 11 轮起点跳到第 5 轮，之后 4 轮只在末尾追加
    store = ConversationStore()
    for i in range(11):
        store.append_turn(1, "c", f"q{i}", f"a{i}")
    first = store.history(1, "c")
    assert first[0].content == "q5" and len(first) == 12
    for i in range(11, 15):
        store.append_turn(1, "c", f"q{i}", f"a{i}")
        assert store.history(1, "c")[:len(first)] == first
    store.append_turn(1, "c", "q15", "a15")
    assert store.history(1, "c")[0].content == "q10"


def test_small_turn_cap_still_drops_in_blocks_by_default():
    # max_turns=2 时块大小被夹到 2：第 3 轮起点跳到第 2 轮，只剩 1 轮；第 4 轮再追加 1 轮
    store = ConversationStore(max_turns=2)
    for i in range(3):
        store.append_turn(1, "c", f"q{i}", f"a{i}")
    assert [m.content for m in store.history(1, "c")] == ["q2", "a2"]
    store.append_turn(1, "c", "q3", "a3")
    assert [m.content for m in store.history(1, "c")] == ["q2", "a2", "q3", "a3"]
