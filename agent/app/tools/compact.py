"""工具结果的结构化压缩（M1-C）。

一次工具调用返回的 JSON 可能很大（持仓、新闻、论坛帖子的列表）。直接按字符截断会破坏 JSON 结构，
也可能删掉用户真正需要的条目（[Codex 审阅第 9 条](../../../docs/agent/long-horizon-plan-codex-review.md)）。
这里做**有界投影**，而不是硬截断：

- 对象保留全部键；列表只保留前若干条，其余条数写进 `_compacted.omittedItems`；
- 过长的字符串字段截到上限、末尾加省略号，计数写进 `_compacted.shortenedTextFields`；
- 输出始终是合法 JSON，且总字符数不超过上限；
- `_compacted.hint` 说明这不是完整数据，需要更多时用更精确的参数重新调用工具。工具都是只读的，
  「重新查询」就是这里的 resource pointer。

压缩是确定性的：不调用模型、不产生额外费用。压缩后的内容进入模型输入，按正常 input token 计费；
压缩前后的大小记在工具调用的追踪 metadata 里（`originalChars` / `resultChars`）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

# 压缩元数据放在这个键下。模型看得到的说明也在这里，避免改系统提示词（提示词版本管理有评测门禁）
COMPACTED_KEY = "_compacted"
REASON = "tool_result_too_large"

# 投影的候选上限：先尽量多保留条目和文字，再逐步收缩，直到能塞进字符预算。
# 列表优先保留前面的条目（Java 接口按时间/相关度排序，前面的通常更相关）。
_ITEM_CAPS = (50, 20, 10, 5, 3, 2, 1)
_STRING_CAPS = (2000, 1000, 500, 200, 100, 50)
_MARKER = "…"


@dataclass
class _Stats:
    # 被省略条目的路径 → 条数，例如 {"items": 150}；嵌套列表记成 "items[]"
    omitted: dict[str, int] = field(default_factory=dict)
    shortened: int = 0


def compact_tool_result(content: str, max_chars: int, *, tool: str | None = None) -> str:
    """把工具结果 JSON 压到 max_chars 字符以内；没超限时原样返回。

    max_chars 至少为 32（配置项 AGENT_TOOL_RESULT_MAX_CHARS 的下限是 256）；
    函数保证返回值是合法 JSON 且不超过 max_chars。
    """
    if max_chars < 32:
        raise ValueError("max_chars 至少为 32")
    if len(content) <= max_chars:
        return content
    marker = tool or "该工具"
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return _compact_unparsed(content, max_chars, marker)
    if not isinstance(data, (dict, list)):
        data = {"data": data}
    for item_cap in _ITEM_CAPS:
        for string_cap in _STRING_CAPS:
            stats = _Stats()
            projected = _project(data, item_cap, string_cap, "", stats)
            if isinstance(projected, list):
                projected = {"items": projected}
            projected[COMPACTED_KEY] = _meta(len(content), max_chars, stats, marker)
            compacted = _dump(projected)
            if len(compacted) <= max_chars:
                return compacted
    return _shape_summary(data, len(content), max_chars, marker)


def _project(value: Any, item_cap: int, string_cap: int, path: str, stats: _Stats) -> Any:
    if isinstance(value, dict):
        return {key: _project(item, item_cap, string_cap, f"{path}.{key}" if path else key, stats)
                for key, item in value.items()}
    if isinstance(value, list):
        kept = value[:item_cap]
        if len(value) > item_cap:
            stats.omitted[path or "$"] = len(value) - item_cap
        return [_project(item, item_cap, string_cap, f"{path}[]", stats) for item in kept]
    if isinstance(value, str) and len(value) > string_cap:
        stats.shortened += 1
        return value[:string_cap] + _MARKER
    return value


def _meta(original_chars: int, max_chars: int, stats: _Stats, tool: str) -> dict[str, Any]:
    return {
        "reason": REASON,
        "originalChars": original_chars,
        "limitChars": max_chars,
        "omittedItems": stats.omitted,
        "shortenedTextFields": stats.shortened,
        "hint": (f"结果超过 {max_chars} 字符，已按字段裁剪，不是完整数据。"
                 f"需要更多数据时用更精确的参数重新调用 {tool}（例如缩小范围、指定股票代码或减少条数），"
                 "不要假设被省略的内容。"),
    }


def _shape_summary(data: Any, original_chars: int, max_chars: int, tool: str) -> str:
    """最极端的情况（单条记录就超预算）：只保留结构摘要（键名、列表条数），仍是合法 JSON。"""
    meta = {"reason": REASON, "originalChars": original_chars,
            "hint": f"结果过大，已省略全部条目，只保留结构摘要；需要数据时用更精确的参数重新调用 {tool}。"}
    for candidate in ({"summary": _shape(data), COMPACTED_KEY: meta},
                      {COMPACTED_KEY: meta},
                      {COMPACTED_KEY: {"reason": REASON, "originalChars": original_chars}}):
        compacted = _dump(candidate)
        if len(compacted) <= max_chars:
            return compacted
    fallback = _dump({COMPACTED_KEY: True})
    return fallback if len(fallback) <= max_chars else "{}"


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _shape(item) for key, item in value.items()}
    if isinstance(value, list):
        return {"count": len(value)}
    return "…"


def _compact_unparsed(content: str, max_chars: int, tool: str) -> str:
    """不是合法 JSON 时退化成「元数据 + 文本前缀」，工具结果正常都是 JSON，这里只做兜底。"""
    meta = {"reason": REASON, "originalChars": len(content),
            "hint": f"结果不是合法 JSON 或过大，只保留开头片段；需要数据时重新调用 {tool}。"}
    budget = max_chars - len(_dump({COMPACTED_KEY: meta, "textPrefix": ""}))
    while budget > 0:
        compacted = _dump({COMPACTED_KEY: meta, "textPrefix": content[:budget]})
        if len(compacted) <= max_chars:
            return compacted
        # 文本里的引号/换行在 JSON 里会转义变长，按比例缩小后再试
        budget = budget * 3 // 4
    fallback = _dump({COMPACTED_KEY: {"reason": REASON, "originalChars": len(content)}})
    return fallback if len(fallback) <= max_chars else _dump({COMPACTED_KEY: True})


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
