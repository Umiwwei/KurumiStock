"""工具结果的结构化压缩（M1-C）。

一次工具调用返回的 JSON 可能很大（持仓、新闻、论坛帖子的列表）。直接按字符截断会破坏 JSON 结构，
也可能删掉用户真正需要的条目（[Codex 审阅第 9 条](../../../docs/agent/long-horizon-plan-codex-review.md)）。
这里做**有界投影**，而不是硬截断：

- 对象保留全部键；列表只保留前若干条，其余条数写进 `_compacted.omittedItems`（同一路径累加）；
- 过长的字符串字段截到上限、末尾加省略号，计数写进 `_compacted.shortenedTextFields`；
- 输出始终是合法 JSON，且总字符数不超过上限；
- `_compacted` 在各条降级路径（正常投影 / 结构摘要 / 非 JSON 兜底）上保持同一组键：
  `reason`、`originalChars`、`limitChars`、`omittedItems`、`shortenedTextFields`、`hint`；
- `hint` 说明这不是完整数据，需要更多时用更精确的参数重新调用工具。工具都是只读的，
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

# 投影边界：列表最多保留 MAX_ITEMS 条、字符串最多保留 MAX_STRING_CHARS 字符。
# 实际保留多少由字符预算决定：先在最小文字上限下二分出能放下的最大条目数（尽量多留条目），
# 再把文字上限二分放宽到预算允许的最大值，避免粗粒度网格白白多丢数据。
MAX_ITEMS = 50
MIN_STRING_CHARS = 50
MAX_STRING_CHARS = 2000
_MARKER = "…"


@dataclass
class _Stats:
    # 被省略条目的路径 → 条数，例如 {"items": 150}；同一路径（嵌套列表）累加
    omitted: dict[str, int] = field(default_factory=dict)
    shortened: int = 0


def compact_tool_result(content: str, max_chars: int, *, tool: str | None = None) -> str:
    """把工具结果 JSON 压到 max_chars 字符以内；没超限时原样返回。

    max_chars 至少为 32（配置项 AGENT_TOOL_RESULT_MAX_CHARS 的下限是 512）；
    函数保证返回值是合法 JSON 且不超过 max_chars。配置范围内 `_compacted` 的键是固定的。
    """
    if max_chars < 32:
        raise ValueError("max_chars 至少为 32")
    if len(content) <= max_chars:
        return content
    tool_name = tool or "该工具"
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return _compact_unparsed(content, max_chars, tool_name)
    # 顶层统一成对象：工具结果正常都是对象；是数组时包成 {"items": [...]}，omittedItems 的路径才能对上
    if isinstance(data, list):
        data = {"items": data}
    elif not isinstance(data, dict):
        data = {"data": data}

    item_cap, fitted = _search_largest(
        lambda cap: _try_fit(data, cap, MIN_STRING_CHARS, len(content), max_chars, tool_name), 1, MAX_ITEMS)
    if item_cap is None:
        return _shape_summary(data, len(content), max_chars, tool_name)
    _, fitted = _search_largest(
        lambda cap: _try_fit(data, item_cap, cap, len(content), max_chars, tool_name),
        MIN_STRING_CHARS, MAX_STRING_CHARS)
    return fitted


def _search_largest(try_value, low: int, high: int):
    """在 [low, high] 上二分找最大的可行值；返回 (值, 结果)，都不可行时值为 None。"""
    best_value: int | None = None
    best_result: str | None = None
    while low <= high:
        mid = (low + high) // 2
        result = try_value(mid)
        if result is None:
            high = mid - 1
        else:
            best_value, best_result = mid, result
            low = mid + 1
    return best_value, best_result


def _try_fit(data: Any, item_cap: int, string_cap: int, original_chars: int, max_chars: int,
             tool: str) -> str | None:
    stats = _Stats()
    projected = _project(data, item_cap, string_cap, "", stats)
    projected[COMPACTED_KEY] = _meta(original_chars, max_chars, stats, tool)
    compacted = _dump(projected)
    return compacted if len(compacted) <= max_chars else None


def _project(value: Any, item_cap: int, string_cap: int, path: str, stats: _Stats) -> Any:
    if isinstance(value, dict):
        return {key: _project(item, item_cap, string_cap, f"{path}.{key}" if path else key, stats)
                for key, item in value.items()}
    if isinstance(value, list):
        kept = value[:item_cap]
        if len(value) > item_cap:
            key = path or "$"
            stats.omitted[key] = stats.omitted.get(key, 0) + (len(value) - item_cap)
        return [_project(item, item_cap, string_cap, f"{path}[]", stats) for item in kept]
    if isinstance(value, str) and len(value) > string_cap:
        stats.shortened += 1
        return value[:string_cap] + _MARKER
    return value


def _meta(original_chars: int, max_chars: int, stats: _Stats, tool: str,
          hint: str | None = None) -> dict[str, Any]:
    return {
        "reason": REASON,
        "originalChars": original_chars,
        "limitChars": max_chars,
        "omittedItems": dict(stats.omitted),
        "shortenedTextFields": stats.shortened,
        "hint": hint or (f"结果超过 {max_chars} 字符，已按字段裁剪，不是完整数据；需要更多数据时用更精确的参数"
                         f"重新调用 {tool}（例如缩小范围、指定股票代码或减少条数），不要假设被省略的内容。"),
    }


def _shape_summary(data: Any, original_chars: int, max_chars: int, tool: str) -> str:
    """单条记录就超预算时只保留结构摘要（键名、列表条数）；仍是合法 JSON 且带固定的 _compacted 键。"""
    stats = _Stats()
    shape = _shape(data, "", stats)
    candidates = (
        (f"结果过大，已省略条目，只保留结构摘要；需要数据时用更精确的参数重新调用 {tool}。",
         {"summary": shape}),
        (f"结果过大，已省略全部数据，只保留元数据；需要数据时用更精确的参数重新调用 {tool}。", {}),
    )
    for hint, payload in candidates:
        compacted = _dump({**payload, COMPACTED_KEY: _meta(original_chars, max_chars, stats, tool, hint=hint)})
        if len(compacted) <= max_chars:
            return compacted
    out = _dump({COMPACTED_KEY: _meta(original_chars, max_chars, stats, tool, hint="结果过大，已省略。")})
    if len(out) <= max_chars:
        return out
    return _dump({COMPACTED_KEY: True})


def _shape(value: Any, path: str, stats: _Stats) -> Any:
    if isinstance(value, dict):
        return {key: _shape(item, f"{path}.{key}" if path else key, stats) for key, item in value.items()}
    if isinstance(value, list):
        key = path or "$"
        stats.omitted[key] = stats.omitted.get(key, 0) + len(value)
        return {"count": len(value)}
    if isinstance(value, str):
        if value:
            stats.shortened += 1
        return _MARKER
    return _MARKER


def _compact_unparsed(content: str, max_chars: int, tool: str) -> str:
    """不是合法 JSON 时退化成「元数据 + 文本前缀」；工具结果正常都是 JSON，这里只做兜底。"""
    stats = _Stats()
    meta = _meta(len(content), max_chars, stats, tool,
                 hint=f"结果不是合法 JSON 或过大，只保留开头片段；需要数据时重新调用 {tool}。")
    budget = max_chars - len(_dump({COMPACTED_KEY: meta, "textPrefix": ""}))
    while budget > 0:
        compacted = _dump({COMPACTED_KEY: meta, "textPrefix": content[:budget]})
        if len(compacted) <= max_chars:
            return compacted
        # 文本里的引号/换行在 JSON 里会转义变长，按比例缩小后再试
        budget = budget * 3 // 4
    out = _dump({COMPACTED_KEY: meta})
    return out if len(out) <= max_chars else _dump({COMPACTED_KEY: True})


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
