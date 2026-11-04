"""写工具的确定性门控（docs/agent/p4-write-plan.md §3.3 第 2 条、D9）。

不靠提示词，也不靠模型自觉。三条规则都在代码里判断，图的两层都检查：工具表里不提供，执行层再拦一次。

- **写意图**：本轮或上一轮的用户消息命中操作词才提供写工具。只看用户消息，不看记忆、工具结果和助手回答，
  所以新闻、帖子、长期记忆里的话打不开这道门。上一轮是为了「帮我买点五粮液」「100 股」这种追问。
  词表漏词的代价是用户要换个说法或去交易页；词表宽的代价只是多提供一次工具，后面还有确认卡片。
- **不可信内容隔离**：本轮读过新闻或论坛之后不再提供写工具。工具结果不进会话历史（app/memory.py），
  所以只管本轮就够；上一轮回答里转述的内容是已知的剩余风险，防线是确认卡片。
- **数量**：每轮最多生成 1 条（D9）。失败的不算，模型可以按错误改正后重试，总次数受工具调用上限约束。

写意图轮不检索新闻（app/runner.py）：RAG 把新闻注入提示词发生在模型调用之前。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

# 单字「买」「卖」有意保留：只用「买入」「下单」这类短语会漏掉「帮我买点五粮液」「把茅台卖了」
WRITE_INTENT = re.compile(
    r"买|卖|抛|下单|挂单|委托|撤单|撤销|撤掉|撤了|取消.{0,8}单|清仓|建仓|加仓|减仓|平仓|自选|\b(?:buy|sell)\b",
    re.IGNORECASE,
)

# 返回内容不可信的工具：新闻来自外部，帖子来自其他用户
UNTRUSTED_TOOLS = frozenset({"search_news", "list_recent_news", "search_forum"})

# 被门控拦下时给模型的错误码。不到 Java，不进 AgentError
WRITE_NOT_ALLOWED = "write_not_allowed"


def has_write_intent(text: str, previous_user_text: str | None = None) -> bool:
    return WRITE_INTENT.search(text) is not None or (
        previous_user_text is not None and WRITE_INTENT.search(previous_user_text) is not None)


def writes_open(calls: Iterable[Mapping[str, Any]], write_tools: Iterable[str]) -> bool:
    """本轮到目前为止的工具调用（name、ok），还能不能再生成待确认记录。写意图由调用方先判断。"""
    names = frozenset(write_tools)
    for call in calls:
        if call["name"] in UNTRUSTED_TOOLS:
            return False
        if call["name"] in names and call.get("ok"):
            return False
    return True
