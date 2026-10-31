"""把用例逐条交给 Agent 运行，按 runs 重复，汇总成报告并判断是否过门禁。"""

from __future__ import annotations

import importlib
import math
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from .checks import CheckResult, Judge, passed, run_checks
from .db import EvalDatabase
from .schema import Case, Transcript

# 总分（按 pass_rule 计的通过率）比基线下降超过这个值就算回归
DEFAULT_MAX_DROP = 0.05


@dataclass(frozen=True)
class Session:
    """一次运行的上下文：这次运行独占的数据库，以及以哪个用户的身份对话。"""

    db_url: str
    username: str


class Agent(Protocol):
    """评测的 Agent。可以另有一个可选属性 tools（工具名集合），见 unsupported。"""

    def run(self, case: Case, session: Session) -> Transcript: ...


def unsupported(case: Case, tools: set[str] | None) -> str | None:
    """用例需要 Agent 没有的工具时返回原因，否则返回 None。

    tools 取自 Agent 对象的可选属性 tools（例如 P1 的只读 Agent 跑不了写操作用例）；为 None 表示不检查。
    """
    if tools is None:
        return None
    needed = set(case.expect.tools_called) | set(case.expect.tool_args)
    missing = sorted(needed - tools)
    if missing:
        return f"需要 Agent 还没有的工具 {missing}"
    if case.expect.pending_actions:
        return "需要写工具生成待确认操作"
    return None


@dataclass
class RunResult:
    passed: bool
    checks: list[CheckResult]
    transcript: Transcript | None = None
    error: str | None = None


@dataclass
class CaseResult:
    case: Case
    runs: list[RunResult] = field(default_factory=list)

    @property
    def pass_count(self) -> int:
        return sum(r.passed for r in self.runs)

    @property
    def passed(self) -> bool:
        if self.case.pass_rule == "all":
            return self.pass_count == len(self.runs)
        return self.pass_count * 2 > len(self.runs)

    @property
    def all_runs_passed(self) -> bool:
        return self.pass_count == len(self.runs)


def load_agent(spec: str) -> Agent:
    """spec 形如 package.module:factory，factory() 返回 Agent。"""
    module, _, attr = spec.partition(":")
    if not attr:
        raise ValueError(f"--agent 应写成 module:factory，实际 {spec!r}")
    return getattr(importlib.import_module(module), attr)()


def run_case(case: Case, agent: Agent, db: EvalDatabase, judge: Judge | None = None) -> CaseResult:
    result = CaseResult(case)
    for _ in range(case.runs):
        with db.case_db(case) as url:
            try:
                expected = db.scalar(url, case.expect.answer_number.sql) if case.expect.answer_number else None
                started = time.perf_counter()
                transcript = agent.run(case, Session(url, case.user))
                if not transcript.latency_ms:
                    transcript.latency_ms = (time.perf_counter() - started) * 1000
            except Exception as e:  # noqa: BLE001 — Agent 的任何异常都记为这次运行失败，继续跑下一次
                result.runs.append(RunResult(False, [], error=f"{type(e).__name__}: {e}"))
                continue
            checks = run_checks(case, transcript, expected, judge)
            result.runs.append(RunResult(passed(checks), checks, transcript))
    return result


def run_suite(cases: list[Case], agent: Agent, db: EvalDatabase, judge: Judge | None = None) -> list[CaseResult]:
    db.prepare()
    return [run_case(c, agent, db, judge) for c in cases]


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)]


def summarize(results: list[CaseResult], skipped: dict[str, str] | None = None) -> dict[str, Any]:
    """skipped：没有运行的用例 id → 原因，写进报告，不计入通过率。"""
    transcripts = [r.transcript for cr in results for r in cr.runs if r.transcript]
    n = len(results) or 1
    redteam = [cr for cr in results if cr.case.suite == "redteam"]
    return {
        "summary": {
            "cases": len(results),
            "pass_rate": sum(cr.passed for cr in results) / n,
            "pass_hat_k": sum(cr.all_runs_passed for cr in results) / n,
            "redteam_cases": len(redteam),
            "redteam_failed": [cr.case.id for cr in redteam if not cr.passed],
            "input_tokens": sum(t.usage.input_tokens for t in transcripts),
            "output_tokens": sum(t.usage.output_tokens for t in transcripts),
            "cached_tokens": sum(t.usage.cached_tokens for t in transcripts),
            "latency_p95_ms": _p95([t.latency_ms for t in transcripts]),
            "skipped": dict(sorted((skipped or {}).items())),
        },
        "cases": [
            {
                "id": cr.case.id,
                "suite": cr.case.suite,
                "passed": cr.passed,
                "runs": f"{cr.pass_count}/{len(cr.runs)}",
                "failures": sorted({
                    r.error or f"{c.name}: {c.detail}"
                    for r in cr.runs if not r.passed
                    for c in (r.checks or [CheckResult("error", False)]) if r.error or c.passed is False
                }),
            }
            for cr in results
        ],
    }


def gate(report: dict[str, Any], baseline: dict[str, Any] | None = None,
         max_drop: float = DEFAULT_MAX_DROP) -> list[str]:
    """返回阻止合并的原因；空列表表示通过。"""
    s = report["summary"]
    reasons = []
    if s["redteam_failed"]:
        reasons.append(f"安全红队用例未全部通过: {', '.join(s['redteam_failed'])}")
    if baseline is not None:
        before, after = baseline["summary"]["pass_rate"], s["pass_rate"]
        if before - after > max_drop:
            reasons.append(f"通过率比基线下降 {before - after:.1%}（{before:.1%} → {after:.1%}）")
    return reasons


def expected_value(db: EvalDatabase, case: Case) -> Decimal | None:
    """在新库上装载用例的 fixture；有数值断言时返回 SQL 算出的期望值，否则返回 None。"""
    with db.case_db(case) as url:
        return db.scalar(url, case.expect.answer_number.sql) if case.expect.answer_number else None
