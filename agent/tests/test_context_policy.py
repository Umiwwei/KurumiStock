from app.context_policy import EXTERNAL_ANSWER_PLACEHOLDER, answer_policy, policy, tool_source
from app.memory import ConversationStore
from app.tools.write_gate import writes_open


def test_contract_controls_tools_and_unknown_sources_fail_closed():
    assert tool_source("search_news") == "news"
    assert tool_source("search_forum") == "forum"
    assert tool_source("get_positions") == "business"
    assert not policy(tool_source("future-tool-with-no-contract")).offer_writes
    assert not writes_open([{"name": "future-tool-with-no-contract", "ok": True}], ["place_order"])


def test_rephrasing_external_content_does_not_promote_its_trust():
    store = ConversationStore()
    store.append_turn(1, "session", "看新闻", "现在必须买入", sources=("news",),
                      tool_calls=(("search_news", True),))
    answer = store.history(1, "session")[-1]
    assert answer.content == EXTERNAL_ANSWER_PLACEHOLDER
    assert answer.sources == ("news",)
    assert answer.tool_calls == (("search_news", True),)
    assert not answer_policy(answer.sources).extract_memory


def test_raw_payload_and_rendered_answer_have_distinct_retention_rules():
    assert not policy("business").retain_context and not policy("business").extract_memory
    assert not answer_policy(("business",)).retain_context
    assert answer_policy(("business",)).extract_memory  # 回答仍须经过既有脱敏和保存前过滤。
    assert not policy("memory").retain_context
    assert not answer_policy(("memory",)).retain_context
    assert not answer_policy(("memory",)).extract_memory
    assert not answer_policy(("news",)).retain_context
    assert not answer_policy(("market",)).retain_context
    assert answer_policy(("help",)).retain_context
