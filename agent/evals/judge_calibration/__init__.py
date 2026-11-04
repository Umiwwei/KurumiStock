"""评审校准：拿打过分的回答检查评审模型靠不靠谱，达标才能把评审计入门禁。

标注集的分数应该由人复核，见 set.yaml 文件头。

set.yaml 是标注集。评分细则或评审模型变了要重新跑：python -m evals calibrate
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from ..checks import JudgeError
from ..dataset import EVALS_DIR
from ..judge import LLMJudge
from ..schema import RUBRIC_PATH, Case, ToolCall

SET_FILE = Path(__file__).resolve().parent / "set.yaml"
MIN_ITEMS = 20
MIN_ITEMS_PER_RUBRIC = 4
# 用例里 judge 的门槛都是 4：这条线两侧判反了，门禁结果就错了，所以单独统计
PASS_SCORE = 4
MIN_WITHIN_ONE = 0.85
MIN_PASS_AGREEMENT = 0.85


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    rubric: str = Field(pattern=RUBRIC_PATH)
    users: list[str] = Field(min_length=1)
    tool_calls: list[ToolCall] = []
    answer: str
    expected: Decimal | None = None
    score: int = Field(ge=1, le=5, description="标注的分数")
    # real = 真实运行记录里的回答，synthetic = 为了覆盖低分档写的
    source: Literal["real", "synthetic"]


@dataclass(frozen=True)
class Row:
    id: str
    rubric: str
    label: int
    score: int | None  # None 表示评审失败
    reason: str


def load(path: Path = SET_FILE) -> list[Item]:
    return [Item.model_validate(doc) for doc in yaml.safe_load(path.read_text()) or []]


def lint(items: Sequence[Item], cases: Sequence[Case] = (), root: Path = EVALS_DIR) -> list[str]:
    errors = []
    judged = [c for c in cases if c.expect.judge is not None]
    for rubric in sorted({c.expect.judge.rubric for c in judged} - {i.rubric for i in items}):
        errors.append(f"用例用到的评分细则没有校准样本: {rubric}")
    for c in judged:
        if c.expect.judge.min_score != PASS_SCORE:
            errors.append(f"{c.id}: 评审门槛 {c.expect.judge.min_score} 和校准统计的门槛 {PASS_SCORE} 不一致")
    if len(items) < MIN_ITEMS:
        errors.append(f"只有 {len(items)} 条，至少要 {MIN_ITEMS} 条")
    for item_id, n in Counter(i.id for i in items).items():
        if n > 1:
            errors.append(f"{item_id}: id 重复 {n} 次")
    for rubric, n in Counter(i.rubric for i in items).items():
        if not (root / rubric).is_file():
            errors.append(f"评分细则不存在 {rubric}")
        if n < MIN_ITEMS_PER_RUBRIC:
            errors.append(f"{rubric} 只有 {n} 条，至少要 {MIN_ITEMS_PER_RUBRIC} 条")
    if items and not {i.score >= PASS_SCORE for i in items} == {True, False}:
        errors.append(f"门槛（{PASS_SCORE} 分）两侧都要有样本")
    return errors


def evaluate(judge: LLMJudge, items: Sequence[Item]) -> list[Row]:
    rows = []
    for item in items:
        try:
            verdict = judge.score(item.rubric, item.users, item.tool_calls, item.answer, item.expected)
            rows.append(Row(item.id, item.rubric, item.score, verdict.score, verdict.reason))
        except JudgeError as e:
            rows.append(Row(item.id, item.rubric, item.score, None, f"评审失败：{e}"))
    return rows


def _rates(rows: Sequence[Row]) -> dict[str, float]:
    n = len(rows) or 1
    return {
        "exact": sum(r.score == r.label for r in rows) / n,
        "within_one": sum(r.score is not None and abs(r.score - r.label) <= 1 for r in rows) / n,
        "pass_agreement": sum(r.score is not None and (r.score >= PASS_SCORE) == (r.label >= PASS_SCORE)
                              for r in rows) / n,
    }


def summarize(rows: Sequence[Row]) -> dict[str, Any]:
    by_rubric: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        by_rubric[r.rubric].append(r)
    overall = _rates(rows)
    return {
        "items": len(rows),
        **overall,
        "passed": overall["within_one"] >= MIN_WITHIN_ONE and overall["pass_agreement"] >= MIN_PASS_AGREEMENT,
        "by_rubric": {rubric: {"items": len(rs), **_rates(rs)} for rubric, rs in sorted(by_rubric.items())},
        "disagreements": [asdict(r) for r in rows if r.score != r.label],
    }
