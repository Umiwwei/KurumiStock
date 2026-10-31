import json

import pytest

from app.tools.compact import compact_tool_result


def test_small_result_is_returned_unchanged():
    content = '{"items":[1,2,3]}'
    assert compact_tool_result(content, 1000) == content


def test_large_list_is_projected_with_counts():
    data = {"items": [{"stockNumber": f"{i:06d}", "stockName": f"股票{i}", "quantity": i} for i in range(500)]}
    content = json.dumps(data, ensure_ascii=False)
    out = compact_tool_result(content, 2000, tool="get_positions")
    assert len(out) <= 2000
    parsed = json.loads(out)
    items = parsed["items"]
    assert 0 < len(items) < 500
    # 保留的条目字段原样，不把单条记录拆掉
    assert items[0] == data["items"][0]
    meta = parsed["_compacted"]
    assert meta["reason"] == "tool_result_too_large"
    assert meta["originalChars"] == len(content) and meta["limitChars"] == 2000
    assert meta["omittedItems"] == {"items": 500 - len(items)}
    assert "get_positions" in meta["hint"]


def test_long_text_fields_are_shortened_not_json_truncated():
    data = {"items": [{"title": "标题", "excerpt": "长" * 5000}]}
    content = json.dumps(data, ensure_ascii=False)
    out = compact_tool_result(content, 400, tool="get_news")
    assert len(out) <= 400
    parsed = json.loads(out)
    assert parsed["items"][0]["title"] == "标题"
    excerpt = parsed["items"][0]["excerpt"]
    assert excerpt.endswith("…") and len(excerpt) < 5000
    assert parsed["_compacted"]["shortenedTextFields"] >= 1


def test_output_is_always_valid_json_within_budget():
    data = {"summary": {"text": "x" * 10000}, "items": [{"a": "y" * 3000, "b": i} for i in range(100)]}
    content = json.dumps(data, ensure_ascii=False)
    for budget in (256, 500, 1000, 5000, 20000):
        out = compact_tool_result(content, budget, tool="get_news")
        assert len(out) <= budget
        json.loads(out)  # 必须是合法 JSON，不能是截断的片段


def test_nested_lists_are_counted_by_path():
    data = {"stockNumber": "000001", "items": [{"n": i, "tags": list(range(100))} for i in range(300)]}
    out = compact_tool_result(json.dumps(data), 1000, tool="get_daily_bars")
    parsed = json.loads(out)
    assert "items" in parsed["_compacted"]["omittedItems"]
    assert len(parsed["items"]) < 300


def test_unparsable_result_falls_back_to_valid_json():
    content = "not json " * 300
    out = compact_tool_result(content, 300)
    assert len(out) <= 300
    parsed = json.loads(out)
    assert parsed["_compacted"]["originalChars"] == len(content)
    assert parsed["textPrefix"].startswith("not json")


def test_escaping_text_still_fits_the_budget():
    # 引号、反斜杠、换行在 JSON 里会转义变长，截前缀时要按序列化后的长度收敛
    content = '"\\\n' * 500
    out = compact_tool_result(content, 300)
    assert len(out) <= 300
    json.loads(out)


def test_budget_must_be_at_least_32():
    with pytest.raises(ValueError):
        compact_tool_result("{}", 0)
    with pytest.raises(ValueError):
        compact_tool_result("{}", 31)
