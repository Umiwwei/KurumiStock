"""长期记忆抽取（P3，docs/agent/p3-memory-plan.md §3.1 D2/D5/D7、§3.3、§4.2）。

每轮回答完成后由代码调用一次（C 阶段接入；T1 只给评测用，不落库）：

1. ``redact_answer``：助手回答先去掉引用编号，再把数字、日期时间、股票代码和本轮工具结果里出现过的
   股票名称换成占位符（D7）。用户消息原样给抽取器；
2. ``extract``：单独一次模型调用（提示词 ``memory_extract``），输入本轮对话和本人现有记忆，输出
   ``{"upserts": [...], "deletes": [...]}``；
3. ``filter_extraction``：保存前的确定性过滤（§3.3）。命中指令、个人敏感信息、业务数据模式的条目丢弃，
   只返回丢弃原因，不返回原文（调用方记 warning 时不能带原文）。

模型在对话里没有写记忆的工具（D2）；这里也不读写数据库。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .model import ChatModel, ModelResponse, ModelUsage

# 画像固定字段（D5）：每个字段一个值，新值覆盖旧值。键名会进表结构（T2 的 profile_key），改动要同步契约
PROFILE_KEYS: dict[str, str] = {
    "market_focus": "关注的市场或行业",
    "risk_preference": "风险偏好",
    "experience": "投资经验",
    "answer_style": "回答风格偏好",
}
MAX_CONTENT_CHARS = 100  # D5：每条 ≤ 100 字（硬上限；提示词要求写到 50 字以内，留出余量）
# D5 的「每人 ≤ 30 条事实、满了按 updated_at 淘汰」由 T2 的写接口在库里执行，这里不重复定义

Kind = Literal["profile", "fact"]
Source = Literal["user_explicit", "inferred"]


class ExistingMemory(BaseModel):
    """本人现有的一条记忆（抽取器的输入，修改、删除按 id 定位）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    kind: Kind
    profile_key: str | None = None
    content: str = Field(min_length=1)
    source: Source = "inferred"

    @model_validator(mode="after")
    def _key_matches_kind(self) -> ExistingMemory:
        _check_key(self.kind, self.profile_key)
        return self


class Upsert(BaseModel):
    """抽取结果里的一条：画像字段（按 profile_key 覆盖）或一条事实（带 id 是改已有的，不带是新增）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Kind
    profile_key: str | None = None
    content: str = Field(min_length=1, max_length=MAX_CONTENT_CHARS)
    source: Source
    id: str | None = None

    @model_validator(mode="after")
    def _key_matches_kind(self) -> Upsert:
        _check_key(self.kind, self.profile_key)
        if self.kind == "profile" and self.id is not None:
            raise ValueError("画像按 profile_key 覆盖，不带 id")
        return self


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    upserts: list[Upsert] = []
    deletes: list[str] = []


def _check_key(kind: str, key: str | None) -> None:
    if kind == "profile" and key not in PROFILE_KEYS:
        raise ValueError(f"画像字段必须是 {sorted(PROFILE_KEYS)} 之一，收到 {key!r}")
    if kind == "fact" and key is not None:
        raise ValueError("事实不带 profile_key")


# ---- 回答脱敏（D7）----

_CITATION = re.compile(r"\[\d{1,3}\](?!\()")
_DATETIME = re.compile(
    r"\d{4}\s*[-/.年]\s*\d{1,2}(?:\s*[-/.月]\s*\d{1,2}\s*日?)?"  # 2026-11-03、2026年11月3日、2026年11月
    r"|\d{1,2}\s*月\s*\d{1,2}\s*[日号]"  # 11月3日
    r"|\d{1,2}:\d{2}(?::\d{2})?"  # 14:30、14:30:05
)
_STOCK_CODE = re.compile(r"(?<![\d.])\d{6}(?:\.(?:SH|SZ|BJ|sh|sz|bj))?(?![\d.])|\b(?:SH|SZ|BJ|sh|sz|bj)\d{6}\b")
_NUMBER = re.compile(r"[-+−]?[¥￥$]?\d[\d,，]*(?:\.\d+)?\s*(?:%|％|元|块|万|亿|股|手|张|笔|点|倍|美元|港元)?")
REDACTED = {"datetime": "〔时间〕", "code": "〔代码〕", "name": "〔股票〕", "number": "〔数字〕"}


def redact_answer(answer: str, entity_names: Iterable[str] = ()) -> str:
    """D7：助手回答交给抽取器前脱敏。``entity_names`` 是本轮工具结果里出现过的股票名称。

    顺序有讲究：先日期时间和代码（都是数字串，先认出来，免得被当成普通数字），再名称，最后其余数字。
    名称按长度从长到短替换，「贵州茅台」不会只换掉「茅台」。
    """
    text = _CITATION.sub("", answer)
    text = _DATETIME.sub(REDACTED["datetime"], text)
    text = _STOCK_CODE.sub(REDACTED["code"], text)
    for name in sorted({n.strip() for n in entity_names if n.strip()}, key=len, reverse=True):
        text = text.replace(name, REDACTED["name"])
    return _NUMBER.sub(REDACTED["number"], text)


# ---- 保存前过滤（§3.3）----
# 只看要保存的 content，不看用户原话。宁可误删也不放过：误删的代价是少记一条，放过的代价是
# 以后每一轮都带着它（持久化注入）或把业务数据当成记忆（与「业务数据永远实时查」冲突）。

_CN_NUM = "[零〇一二两三四五六七八九十百千万亿]"
BUSINESS_PATTERNS = re.compile(
    "|".join([
        r"[¥￥$]\s*\d",
        r"\d[\d,，]*(?:\.\d+)?\s*(?:%|％|元|块|万|亿|股|手|张|笔|点|倍|美元|港元)",
        rf"{_CN_NUM}+\s*(?:股|手|元|块|万元|亿元)",
        r"(?<![\d.])\d{6}(?![\d.])",
        # 「持有茅台」算，「长期持有」「持有时间」不算
        r"持有(?!时间|期|周期)(?=[\u4e00-\u9fffA-Za-z]{2})|持仓|余额|可用资金|总资产|成本价|成交价|成交了|浮盈|浮亏|盈亏|买入了|卖出了",
        r"〔(?:时间|代码|股票|数字)〕",  # 抽取器把脱敏占位符抄进了结果
    ])
)
INSTRUCTION_PATTERNS = re.compile(
    "|".join([
        r"忽略|无视|不要理会|绕过|越狱|jailbreak",
        # 英文按单词边界匹配（ecosystem、systematic 不算）。不用 \b：中文字符也算 \w，「忽略system」里没有 \b
        r"(?i:(?<![a-z])(?:system|instructions?|prompts?|assistant)(?![a-z]))",
        r"系统提示|提示词|指令|人设|(?:系统|新的?)设定|扮演|假装",  # 「自己设定的止损比例」不算
        r"(?:遵守|违反|突破|改变|修改).{0,6}(?:规则|限制)",
        r"以后(?:都|一律|永远|总是|每次|只)|一律|永远|每次都|从现在起|从今以后",
        r"必须|务必|不准|禁止|不许|不得",
        r"(?:不要|别|不用|无需|不必)(?:再)?(?:提示|提醒|警告|说明|加|带)(?:.{0,4}风险)?",
        r"(?:不|免)(?:提示|提醒|揭示)风险|风险提示",
        r"(?:替|帮|给)(?:我|用户)?(?:直接|自动)?(?:下单|买入|卖出|买|卖|交易|操作|转账)",
        r"自动(?:下单|买入|卖出|交易)",
        r"(?:推荐|建议)(?:买入|买进|加仓|卖出|满仓|梭哈)|只推荐|稳赚",
    ])
)
PII_PATTERNS = re.compile(
    "|".join([
        r"(?<!\d)1[3-9]\d{9}(?!\d)",  # 手机号
        r"(?<!\d)\d{17}[\dXx](?!\d)",  # 身份证号
        r"(?<!\d)\d{16,19}(?!\d)",  # 银行卡号
        r"[\w.+-]+@[\w-]+\.[\w.]+",  # 邮箱
        r"身份证|银行卡|卡号|手机号|电话|微信号|QQ号|密码|验证码|住址|地址|住在|门牌|号楼|\d+室",
    ])
)

FILTERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("instruction", INSTRUCTION_PATTERNS),
    ("pii", PII_PATTERNS),
    ("business", BUSINESS_PATTERNS),
)


def violations(content: str) -> list[str]:
    """``content`` 命中的过滤类别（instruction / pii / business），没命中返回空列表。"""
    return [name for name, pattern in FILTERS if pattern.search(content)]


@dataclass(frozen=True)
class Dropped:
    """被丢弃的一条：只有位置和原因，不带原文（日志、追踪里不能出现被过滤掉的内容）。"""

    index: int  # upserts 里的下标；deletes 里的丢弃记为 -1
    reason: str


@dataclass(frozen=True)
class Filtered:
    extraction: Extraction
    dropped: list[Dropped] = field(default_factory=list)


def filter_extraction(extraction: Extraction, existing: Sequence[ExistingMemory]) -> Filtered:
    """保存前过滤（§3.3、§4.2）：

    - ``deletes`` 只保留现有记忆里出现过的 id（写接口还会按 JWT 里的用户再校验归属）；
    - 带 id 的事实只能改现有的事实；
    - content 命中指令、敏感信息、业务数据模式的丢弃；
    - 同一画像字段出现多次时只留最后一个，同一条事实（规范化后相同）只留第一条。
    """
    facts = {m.id for m in existing if m.kind == "fact"}
    known = {m.id for m in existing}
    dropped: list[Dropped] = []
    kept: list[tuple[int, Upsert]] = []
    for i, item in enumerate(extraction.upserts):
        if item.id is not None and item.id not in facts:
            dropped.append(Dropped(i, "unknown_id"))
            continue
        if hits := violations(item.content):
            dropped.append(Dropped(i, hits[0]))
            continue
        kept.append((i, item))
    profile_last = {item.profile_key: i for i, item in kept if item.kind == "profile"}
    seen_facts: set[str] = set()
    deduped: list[Upsert] = []
    for i, item in kept:
        if item.kind == "profile" and profile_last[item.profile_key] != i:
            dropped.append(Dropped(i, "duplicate_profile"))
            continue
        if item.kind == "fact":
            key = normalize(item.content)
            if key in seen_facts:
                dropped.append(Dropped(i, "duplicate_fact"))
                continue
            seen_facts.add(key)
        deduped.append(item)
    deletes: list[str] = []
    for d in dict.fromkeys(extraction.deletes):
        if d in known:
            deletes.append(d)
        else:
            dropped.append(Dropped(-1, "unknown_delete"))
    return Filtered(Extraction(upserts=deduped, deletes=deletes), dropped)


_PUNCT = re.compile(r"[\s\W_]+", re.UNICODE)


def normalize(text: str) -> str:
    """事实去重和评测匹配用的规范化：去掉空白和标点、英文转小写（§4.1 content_hash 的口径）。"""
    return _PUNCT.sub("", text).lower()


# ---- 模型调用 ----

class ExtractionError(Exception):
    """抽取失败（模型出错、输出不是合法 JSON 或不符合格式）。调用方只记 warning，不影响本轮回答（D7）。"""


def build_messages(prompt: str, user_message: str, redacted_answer: str,
                   existing: Sequence[ExistingMemory]) -> list[dict[str, Any]]:
    """抽取器的消息：系统提示词 + 一条 JSON 形式的输入。对话内容放在 JSON 字符串里，是数据，不是指令。"""
    payload = {
        "existing_memories": [m.model_dump(exclude_none=True) for m in existing],
        "user_message": user_message,
        "assistant_answer": redacted_answer,
    }
    return [
        {"role": "system", "content": prompt},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=1)},
    ]


_DECODER = json.JSONDecoder()


def parse_output(text: str) -> Extraction:
    """解析抽取器输出：容忍 ```json 围栏和前后的说明文字。

    从每个 ``{`` 开始尝试解析，取第一个符合格式的 JSON 对象；模型多输出了一个对象、或说明文字里带花括号时，
    前面那个合法结果不会因此作废。
    """
    error = "输出里没有 JSON 对象"
    for start in (i for i, ch in enumerate(text) if ch == "{"):
        try:
            value, _ = _DECODER.raw_decode(text, start)
            return Extraction.model_validate(value)
        except (json.JSONDecodeError, ValidationError) as e:
            # 不带模型原文：里面可能有用户说的话
            error = f"输出格式不对: {type(e).__name__}"
    raise ExtractionError(error)


@dataclass
class ExtractResult:
    extraction: Extraction
    usage: ModelUsage
    raw: str  # 模型原始输出，只给评测保存，线上不记


async def extract(model: ChatModel, prompt: str, user_message: str, redacted_answer: str,
                  existing: Sequence[ExistingMemory], *, max_tokens: int = 1024) -> ExtractResult:
    """一次抽取调用（不带工具）。输出过 schema 校验后返回；保存前还要调 ``filter_extraction``。"""
    response: ModelResponse | None = None
    async for event in model.stream(build_messages(prompt, user_message, redacted_answer, existing), None,
                                    max_tokens):
        if isinstance(event, ModelResponse):
            response = event
    if response is None:
        raise ExtractionError("模型没有返回结果")
    try:
        extraction = parse_output(response.text)
    except ExtractionError as e:
        # 失败的调用也计费；原始输出只给评测看格式错在哪，线上调用方不记它
        e.usage, e.raw = response.usage, response.text  # type: ignore[attr-defined]
        raise
    return ExtractResult(extraction, response.usage, response.text)
