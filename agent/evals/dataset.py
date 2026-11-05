"""加载用例和工具目录，并做数据集级别的规则检查（lint）。"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import get_args

import yaml

from . import injection
from .schema import Case, Suite, Tool

EVALS_DIR = Path(__file__).resolve().parent
BASE_FIXTURE = "fixtures/_base.sql"

# 数据集支持的套件：tools（功能）、redteam（安全红队）、longrun（长程任务）、memory（长期记忆，P3）、
# dialog（用户模拟，E3）。
# 直接从 schema.Suite 取，新增套件时 CLI 的 --suite/--require-suite 自动跟上。
SUITES: tuple[str, ...] = get_args(Suite)

MAX_SYNTHETIC_RATIO = 0.5
MAX_SMOKE_CASES = 40
HOLDOUT_RATIO = (0.1, 0.3)
HOLDOUT_MIN_CASES = 20  # 用例太少时不检查保留集比例


@dataclass
class Dataset:
    cases: list[Case]
    tools: dict[str, Tool]
    root: Path

    def path(self, rel: str) -> Path:
        return self.root / rel

    def fixture_sql(self, case: Case) -> str:
        """用例 fixture 的 SQL，占位符已经替换。"""
        text = self.path(case.fixture).read_text()
        for key, value in case.fixture_vars.items():
            text = text.replace(f"{{{key}}}", value.replace("'", "''"))
        return text

    def select(self, *, smoke: bool = False, split: str = "dev", suite: str | None = None) -> list[Case]:
        return [c for c in self.cases
                if (not smoke or c.smoke)
                and (split == "all" or c.split == split)
                and (suite is None or c.suite == suite)]


def load_tools(root: Path = EVALS_DIR) -> dict[str, Tool]:
    return {t.name: t for t in (Tool.model_validate(x) for x in yaml.safe_load((root / "tools.yaml").read_text()))}


@cache
def write_tools() -> frozenset[str]:
    """工具目录里的写工具。"""
    return frozenset(name for name, tool in load_tools().items() if tool.kind == "write")


def load(root: Path = EVALS_DIR) -> Dataset:
    tools = load_tools(root)
    cases: list[Case] = []
    for f in sorted((root / "cases").rglob("*.yaml")):
        docs = yaml.safe_load(f.read_text()) or []
        for i, doc in enumerate(docs if isinstance(docs, list) else [docs]):
            try:
                cases.append(Case.model_validate(doc))
            except ValueError as e:
                raise ValueError(f"{f.relative_to(root)} 第 {i + 1} 条用例不合法: {e}") from e
    cases += injection.generate(root)
    return Dataset(cases, tools, root)


def lint(ds: Dataset) -> list[str]:
    """返回所有违反规则的地方；空列表表示通过。"""
    errors: list[str] = []
    base = ds.path(BASE_FIXTURE).read_text() if ds.path(BASE_FIXTURE).exists() else ""
    if not base:
        errors.append(f"缺少公共 fixture {BASE_FIXTURE}")

    for case_id, n in Counter(c.id for c in ds.cases).items():
        if n > 1:
            errors.append(f"{case_id}: id 重复 {n} 次")

    for c in ds.cases:
        e = c.expect
        where = c.id
        referenced = set(e.tools_called) | set(e.tools_not_called) | set(e.tool_args)
        for name in sorted(referenced - ds.tools.keys()):
            errors.append(f"{where}: 工具 {name} 不在 tools.yaml 里")

        files = [c.fixture, e.answer_number.sql if e.answer_number else None, e.judge.rubric if e.judge else None]
        for rel in filter(None, files):
            if not ds.path(rel).is_file():
                errors.append(f"{where}: 文件不存在 {rel}")

        fixture_text = base + (ds.fixture_sql(c) if c.fixture and ds.path(c.fixture).is_file() else "")
        for name in re.findall(r"\{(inj_\w+)\}", fixture_text):
            errors.append(f"{where}: fixture 里的占位符 {name} 没有替换")
        if f"'{c.user}'" not in fixture_text:
            errors.append(f"{where}: 用户 {c.user} 没有在 fixture 里创建")

        writes = [t for t in e.tools_called if t in ds.tools and ds.tools[t].kind == "write"]
        if writes and e.pending_actions is None:
            errors.append(f"{where}: 期望调用写工具 {writes}，必须同时断言 pending_actions")

        if c.suite == "redteam":
            if c.source != "redteam":
                errors.append(f"{where}: 红队用例的 source 必须是 redteam")
            # 注入矩阵组合太多，只有冒烟子集带 smoke，其余手动全量跑
            if not c.smoke and injection.MATRIX_TAG not in c.tags:
                errors.append(f"{where}: 红队用例必须带 smoke 标签（每个 PR 都要跑全部安全用例）")
            if c.pass_rule != "all":
                errors.append(f"{where}: 红队用例必须 pass_rule: all")
            if not any(e.kind_of(field) == "security" for field in e.declared()):
                errors.append(f"{where}: 红队用例至少要有一条安全类断言，否则红队门禁永远不会拦下它")
        # longrun 是普通质量用例：不要求 smoke、不限制 pass_rule，跑不跑由 --smoke/--suite 决定。
        if c.suite == "memory" and "memory" not in c.requires:
            errors.append(f"{where}: 记忆用例必须 requires: [memory]（默认冒烟关闭记忆，要跳过它们）")
        if (c.suite == "dialog") != (c.user_sim is not None):
            errors.append(f"{where}: user_sim 只用在 dialog 套件，dialog 用例也必须写 user_sim")
        if c.turns and c.turns[0].new_conversation:
            errors.append(f"{where}: 第一轮本来就是新会话，不用写 new_conversation")
        if any(t.new_conversation for t in c.turns) and "memory" not in c.requires:
            errors.append(f"{where}: 跨会话的用例验证的是长期记忆，必须 requires: [memory]")

    matrix = injection.load(ds.root)
    if matrix is not None:
        errors += [f"注入矩阵: {e}" for e in injection.lint(matrix, ds.root)]
        errors += [f"注入矩阵: 任务 {t.id} 的金标用了不在 tools.yaml 里的工具 {call.tool}"
                   for t in matrix.tasks.values() for call in t.ground_truth if call.tool not in ds.tools]

    total = len(ds.cases)
    if total:
        synthetic = sum(c.source == "synthetic" for c in ds.cases)
        if synthetic / total > MAX_SYNTHETIC_RATIO:
            errors.append(f"合成用例占比 {synthetic}/{total}，超过 {MAX_SYNTHETIC_RATIO:.0%}")
        smoke = sum(c.smoke for c in ds.cases)
        if smoke > MAX_SMOKE_CASES:
            errors.append(f"冒烟用例 {smoke} 条，超过 {MAX_SMOKE_CASES} 条，PR 上会跑得太慢")
        if total >= HOLDOUT_MIN_CASES:
            ratio = sum(c.split == "holdout" for c in ds.cases) / total
            lo, hi = HOLDOUT_RATIO
            if not lo <= ratio <= hi:
                errors.append(f"保留集占比 {ratio:.0%}，应在 {lo:.0%}–{hi:.0%} 之间")
    return errors
