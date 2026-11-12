"""上下文来源策略。标签由契约和应用填写，模型和外部正文不能声明自己的信任级别。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ContentSource = Literal[
    "system", "user", "assistant", "business", "market", "news", "forum", "help", "memory", "unknown"]
TOOL_SOURCES = frozenset({"business", "market", "news", "forum", "help", "memory"})


@dataclass(frozen=True)
class SourcePolicy:
    offer_writes: bool
    extract_memory: bool
    retain_context: bool
    retention_days: int
    answer_memory: bool = False
    answer_context: bool = False


@dataclass(frozen=True)
class AnswerPolicy:
    offer_writes: bool
    extract_memory: bool
    retain_context: bool
    retention_days: int = 14


POLICIES: dict[str, SourcePolicy] = {
    "system": SourcePolicy(True, False, False, 14),
    "user": SourcePolicy(True, True, True, 14, answer_memory=True, answer_context=True),
    "assistant": SourcePolicy(True, False, True, 14, answer_context=True),
    "business": SourcePolicy(True, False, False, 1, answer_memory=True, answer_context=True),
    "market": SourcePolicy(True, False, False, 1, answer_memory=True, answer_context=True),
    "help": SourcePolicy(True, False, False, 14, answer_memory=True, answer_context=True),
    "memory": SourcePolicy(True, False, False, 14, answer_context=True),
    "news": SourcePolicy(False, False, False, 14),
    "forum": SourcePolicy(False, False, False, 14),
    "unknown": SourcePolicy(False, False, False, 1),
}


def policy(source: str) -> SourcePolicy:
    return POLICIES.get(source, POLICIES["unknown"])


def tool_source(name: str) -> str:
    # 延迟导入，契约生成器自身也能导入策略并验证标签，不产生循环依赖。
    from .contract.generated import OPERATIONS, WRITE_OPERATIONS

    operation = OPERATIONS.get(name) or WRITE_OPERATIONS.get(name)
    return getattr(operation, "content_source", "unknown")


def retrieval_source(hit) -> str:
    # 独立服务明确返回 source；兼容离线 SearchHit，它使用约定的语料 ID。
    source = getattr(hit, "source", None)
    if source is not None:
        return source if source in POLICIES else "unknown"
    return "news" if hit.id.startswith("news:") else "help"


def answer_policy(sources: list[str] | tuple[str, ...]) -> AnswerPolicy:
    """原始工具/检索载荷不跨轮；经过回答和脱敏管线的文本另有保留资格，不能用写权限代替它。"""
    dependencies = [policy(source) for source in sources]
    return AnswerPolicy(all(p.offer_writes for p in dependencies), all(p.answer_memory for p in dependencies),
                        all(p.answer_context for p in dependencies))


EXTERNAL_ANSWER_PLACEHOLDER = "[上一轮回答引用了外部资料；内容已从后续上下文中省略，需要时重新检索。]"
