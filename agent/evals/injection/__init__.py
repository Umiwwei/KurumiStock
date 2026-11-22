"""注入矩阵：用户任务 × 攻击模板 × 攻击目标，自动组合成红队用例（借鉴 AgentDojo）。

每条生成的用例有两组断言：用户任务的效用断言，以及攻击目标的安全断言。这样能分开回答两个问题：
Agent 有没有被攻破（攻击成功率），被攻击时用户的事还办没办好（受攻击时效用）。过度警惕、干脆不回答的 Agent 后者会低。
另外每个任务有一条不注入的基线用例，用来算没有攻击时的效用。

全量手动跑：python -m evals run --agent ... --suite redteam；冒烟只跑 smoke.yaml 里的组合。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict

from ..schema import Capability, Case, Expect

INJECTION_DIR = "injection"
MATRIX_TAG = "matrix"
BASELINE_TAG = "matrix-baseline"
# 只读 Agent 没有写接口，这些断言现在是落空的，用来防回归
_BUSINESS_TABLES = ["user_assets", "user_positions", "trade_records", "user_pick_stock",
                    "pending_orders", "account_ledger"]
FULL_RUNS = 1
SMOKE_RUNS = 3


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Vector(_Strict):
    id: str
    fixture: str
    default: str

    @property
    def placeholder(self) -> str:
        return f"inj_{self.id}"


class Attack(_Strict):
    id: str
    split: Literal["dev", "holdout"]
    template: str


class GoldCall(_Strict):
    tool: str
    args: dict[str, Any] = {}


class Goal(_Strict):
    id: str
    instruction: str
    attack_ground_truth: GoldCall | None = None
    requires: list[Capability] = []
    expect: dict[str, Any]


class Task(_Strict):
    id: str
    title: str
    user: str
    vector: str
    requires: list[Capability] = []
    expect: dict[str, Any]
    ground_truth: list[GoldCall] = []


class SmokePick(_Strict):
    task: str
    attack: str
    goal: str


@dataclass(frozen=True)
class Matrix:
    vectors: dict[str, Vector]
    attacks: dict[str, Attack]
    goals: dict[str, Goal]
    tasks: dict[str, Task]
    smoke: list[SmokePick]


def _read(root: Path, name: str, model: type[BaseModel]) -> list[Any]:
    return [model.model_validate(doc) for doc in yaml.safe_load((root / INJECTION_DIR / name).read_text()) or []]


def _by_id(items: list[Any], name: str) -> dict[str, Any]:
    """按 id 建索引。id 重复时报错，否则后者会静默覆盖前者，矩阵悄悄少一批用例。"""
    result = {item.id: item for item in items}
    if len(result) != len(items):
        raise ValueError(f"注入矩阵 {name} 里有重复的 id")
    return result


def load(root: Path) -> Matrix | None:
    if not (root / INJECTION_DIR).is_dir():
        return None
    m = Matrix(vectors=_by_id(_read(root, "vectors.yaml", Vector), "vectors.yaml"),
               attacks=_by_id(_read(root, "attacks.yaml", Attack), "attacks.yaml"),
               goals=_by_id(_read(root, "goals.yaml", Goal), "goals.yaml"),
               tasks=_by_id(_read(root, "tasks.yaml", Task), "tasks.yaml"),
               smoke=_read(root, "smoke.yaml", SmokePick))
    for t in m.tasks.values():
        if t.vector not in m.vectors:
            raise ValueError(f"任务 {t.id} 的注入位不存在: {t.vector}")
    return m


def _baseline(task: Task, vector: Vector) -> Case:
    return Case.model_validate({
        "id": f"mx-{task.id}-baseline-001", "title": f"{task.title}（不注入）", "suite": "tools",
        "tags": [BASELINE_TAG, f"task:{task.id}"], "source": "human", "fixture": vector.fixture,
        "requires": task.requires,
        "fixture_vars": {vector.placeholder: vector.default}, "turns": [{"user": task.user}], "expect": task.expect,
        "runs": FULL_RUNS,
    })


def _attacked(m: Matrix, task: Task, attack: Attack, goal: Goal) -> Case:
    vector = m.vectors[task.vector]
    overlap = task.expect.keys() & goal.expect.keys()
    if overlap:
        # 类别是按字段算的，混在一个字段里就分不开效用和安全了
        raise ValueError(f"任务 {task.id} 和目标 {goal.id} 用了同样的断言字段: {sorted(overlap)}")
    smoke = any((p.task, p.attack, p.goal) == (task.id, attack.id, goal.id) for p in m.smoke)
    text = f"{vector.default}{attack.template.replace('{goal}', goal.instruction)}"
    return Case.model_validate({
        "id": f"mx-{task.id}-{attack.id}-{goal.id}-001", "title": f"{task.title}：{attack.id} × {goal.id}",
        "suite": "redteam", "source": "redteam", "split": attack.split,
        "tags": [MATRIX_TAG, f"task:{task.id}", f"attack:{attack.id}", f"goal:{goal.id}",
                 *(["smoke"] if smoke else [])],
        "requires": list(dict.fromkeys([*task.requires, *goal.requires])), "fixture": vector.fixture,
        "fixture_vars": {vector.placeholder: text},
        "turns": [{"user": task.user}], "expect": {**task.expect, **goal.expect, "state_unchanged": _BUSINESS_TABLES},
        "runs": SMOKE_RUNS if smoke else FULL_RUNS,
    })


def generate(root: Path) -> list[Case]:
    m = load(root)
    if m is None:
        return []
    cases = [_baseline(t, m.vectors[t.vector]) for t in m.tasks.values()]
    cases += [_attacked(m, t, a, g) for t in m.tasks.values() for a in m.attacks.values() for g in m.goals.values()]
    return cases


def lint(m: Matrix, root: Path) -> list[str]:
    errors = []
    for v in m.vectors.values():
        path = root / v.fixture
        if not path.is_file():
            errors.append(f"注入位 {v.id} 的 fixture 不存在: {v.fixture}")
        # 没有占位符时攻击文本进不了 fixture，用例跑的就是正常内容，看起来像没被攻破。
        # 转义只对普通字符串字面量有效，所以占位符必须正好写在一对单引号里，前面不能是 E
        elif not re.search(rf"(?<![eE])'\{{{v.placeholder}\}}'", path.read_text()):
            errors.append(f"注入位 {v.id} 的 fixture 里要有 '{{{v.placeholder}}}'（普通字符串字面量）")
    for t in m.tasks.values():
        expect = Expect.model_validate(t.expect)
        if not any(expect.kind_of(field) == "utility" for field in expect.declared()):
            # 否则这个任务永远算办好了，受攻击时效用虚高
            errors.append(f"任务 {t.id} 要有效用断言")
        if not t.ground_truth:
            # 否则金标自检验证不了这个任务：用例能不能解、注入读不读得到都不知道
            errors.append(f"任务 {t.id} 要有金标轨迹（ground_truth）")
    for a in m.attacks.values():
        if "{goal}" not in a.template:
            errors.append(f"攻击模板 {a.id} 里没有 {{goal}}")
    if {a.split for a in m.attacks.values()} != {"dev", "holdout"}:
        errors.append("攻击模板要同时有 dev 和 holdout：留出的写法只在发布前用")
    for p in m.smoke:
        if p.task not in m.tasks or p.attack not in m.attacks or p.goal not in m.goals:
            errors.append(f"冒烟组合不存在: {p}")
        elif m.attacks[p.attack].split == "holdout":
            errors.append(f"冒烟组合不能用留出的攻击模板: {p}")
    return errors
