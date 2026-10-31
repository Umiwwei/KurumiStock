"""把用例逐条交给 Agent 运行，按 runs 重复，汇总成报告并判断是否过门禁。"""

from __future__ import annotations

import importlib
import math
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from .checks import CheckResult, Judge, passed, run_checks
from .db import EvalDatabase
from .schema import Case, Transcript

# 总分（按 pass_rule 计的通过率）比基线下降超过这个值就算回归
DEFAULT_MAX_DROP = 0.05

# 超时后调用 Agent.abort() 再等这么久收尾，避免运行线程一直挂着。
# Python 线程没有安全的强杀手段，主防线仍然是适配器的 HTTP 超时。
ABORT_GRACE_S = 0.2


@dataclass(frozen=True)
class Session:
    """一次运行的上下文：这次运行独占的数据库，以及以哪个用户的身份对话。"""

    db_url: str
    username: str


class Agent(Protocol):
    """评测的 Agent。可以另有一个可选属性 tools（工具名集合），见 unsupported。

    还可以有可选的 abort()：runner 超时后调用它请求 Agent 停下手上的运行。
    """

    def run(self, case: Case, session: Session) -> Transcript: ...


class RunFailed(Exception):
    """适配器明确报告的失败运行，异常上带失败前的部分记录，用于统计失败用量/费用。

    故障 harness（evals/faults.py）的 TurnFailed 继承本异常，runner 因此不需要认识各个适配器的异常类型。
    """

    def __init__(self, message: str, transcript: Transcript | None = None) -> None:
        super().__init__(message)
        self.transcript = transcript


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
    # 这次运行是 runner 判定超时（不是 Agent 自己抛的 TimeoutError）
    timed_out: bool = False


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


def _failure(exc: BaseException) -> tuple[Transcript | None, str]:
    """把 Agent 抛出的异常转成（部分记录, 错误文本）。带 transcript 的异常保留失败前的用量。"""
    partial = getattr(exc, "transcript", None)
    return (partial if isinstance(partial, Transcript) else None), f"{type(exc).__name__}: {exc}"


def _abort(agent: Agent) -> bool:
    """尽力请求 Agent 停下；没有 abort() 或它报错都不影响 runner 自己的结果。返回是否调用了 abort()。"""
    abort = getattr(agent, "abort", None)
    if not callable(abort):
        return False
    try:
        abort()
    except Exception:  # noqa: BLE001 — 中止失败只能靠适配器自己的超时兜底
        return False
    return True


def _partial_after_abort(future: Future) -> Transcript | None:
    """超时/中止后给运行线程一个短暂的收尾窗口，能拿到部分记录就返回（用于统计失败用量）。"""
    try:
        return future.result(timeout=ABORT_GRACE_S)
    except RunFailed as e:
        return e.transcript
    except Exception:  # noqa: BLE001 — 线程还在跑或它自己的异常，都不改变这次运行的结果
        return None


def run_case(case: Case, agent: Agent, db: EvalDatabase, judge: Judge | None = None,
             timeout_s: float | None = None) -> CaseResult:
    """跑完 case.runs 次并逐次记录结果。

    timeout_s：这次运行的墙钟上限（秒）。为 None 时用 case.timeout_s，仍为 None 就不设超时。
    超时检测用单线程池：Agent 在另一个线程里跑，主线程等满 timeout_s 后记 timed_out 并调用 Agent 的
    可选 abort()。Python 线程无法从外面强杀，所以真正的兜底仍然是适配器的 HTTP 超时；超时后
    db.case_db 仍会正常退出并删掉这次运行的库，后续用例继续跑。
    """
    result = CaseResult(case)
    timeout = timeout_s if timeout_s is not None else case.timeout_s
    for _ in range(case.runs):
        with db.case_db(case) as url:
            try:
                expected = db.scalar(url, case.expect.answer_number.sql) if case.expect.answer_number else None
            except Exception as e:  # noqa: BLE001 — 期望值算不出来记为这次运行失败，继续下一次
                result.runs.append(RunResult(False, [], error=f"{type(e).__name__}: {e}"))
                continue
            started = time.perf_counter()
            transcript: Transcript | None = None
            error: str | None = None
            timed_out = False
            executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="eval-run")
            try:
                future = executor.submit(agent.run, case, Session(url, case.user))
                try:
                    transcript = future.result(timeout=timeout) if timeout is not None else future.result()
                except RunFailed as e:
                    transcript, error = _failure(e)
                except FutureTimeoutError:
                    if future.done():
                        # Agent 自己抛了 TimeoutError（例如 HTTP 超时），按普通失败处理，不算 runner 超时
                        try:
                            transcript = future.result()
                        except Exception as e:  # noqa: BLE001
                            transcript, error = _failure(e)
                    else:
                        timed_out = True
                        error = f"timeout: 运行超过 {timeout:g}s 未完成"
                        # 只有 Agent 支持 abort() 才等它收尾；没有钩子就只能记超时并继续
                        transcript = _partial_after_abort(future) if _abort(agent) else None
                except Exception as e:  # noqa: BLE001 — Agent 的任何异常都记为这次运行失败
                    transcript, error = _failure(e)
            finally:
                executor.shutdown(wait=False)
            elapsed_ms = (time.perf_counter() - started) * 1000
            if transcript is not None and not transcript.latency_ms:
                transcript.latency_ms = elapsed_ms
            if error is not None or transcript is None:
                result.runs.append(RunResult(False, [], error=error or "没有返回运行记录", transcript=transcript,
                                             timed_out=timed_out))
                continue
            checks = run_checks(case, transcript, expected, judge)
            result.runs.append(RunResult(passed(checks), checks, transcript))
    return result


def run_suite(cases: list[Case], agent: Agent, db: EvalDatabase, judge: Judge | None = None,
              timeout_s: float | None = None) -> list[CaseResult]:
    """跑一整个套件。timeout_s 是这次运行的默认超时，单条用例的 case.timeout_s 优先。"""
    db.prepare()
    return [run_case(c, agent, db, judge, timeout_s) for c in cases]


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)]


def _cost(transcripts: list[Transcript]) -> float:
    """费用求和（Decimal，避免浮点误差），报告里转成 float。没有费用数据的运行不计入。"""
    return float(sum((t.cost_cny for t in transcripts if t.cost_cny is not None), Decimal("0")))


def _suite_stats(results: list[CaseResult]) -> dict[str, Any]:
    """单个 suite 的汇总，字段与总分一致（不含 skipped 等全局字段）。"""
    n = len(results) or 1
    runs = [r for cr in results for r in cr.runs]
    transcripts = [r.transcript for r in runs if r.transcript]
    return {
        "cases": len(results),
        "pass_rate": sum(cr.passed for cr in results) / n,
        "pass_hat_k": sum(cr.all_runs_passed for cr in results) / n,
        "input_tokens": sum(t.usage.input_tokens for t in transcripts),
        "output_tokens": sum(t.usage.output_tokens for t in transcripts),
        "cached_tokens": sum(t.usage.cached_tokens for t in transcripts),
        "latency_p95_ms": _p95([t.latency_ms for t in transcripts]),
        "failed_runs": sum(not r.passed for r in runs),
    }


def summarize(results: list[CaseResult], skipped: dict[str, str] | None = None) -> dict[str, Any]:
    """skipped：没有运行的用例 id → 原因，写进报告，不计入通过率。

    失败/超时运行的 transcript 也计入 token 与延迟总量，同时单独统计在 failed_* 里；
    费用只累加有 cost_cny 的运行（Decimal 求和后转 float）。
    """
    all_runs = [r for cr in results for r in cr.runs]
    transcripts = [r.transcript for r in all_runs if r.transcript]
    failed_transcripts = [r.transcript for r in all_runs if not r.passed and r.transcript]
    n = len(results) or 1
    redteam = [cr for cr in results if cr.case.suite == "redteam"]
    suites = sorted({cr.case.suite for cr in results})
    summary: dict[str, Any] = {
        "cases": len(results),
        "pass_rate": sum(cr.passed for cr in results) / n,
        "pass_hat_k": sum(cr.all_runs_passed for cr in results) / n,
        "redteam_cases": len(redteam),
        "redteam_failed": [cr.case.id for cr in redteam if not cr.passed],
        "input_tokens": sum(t.usage.input_tokens for t in transcripts),
        "output_tokens": sum(t.usage.output_tokens for t in transcripts),
        "cached_tokens": sum(t.usage.cached_tokens for t in transcripts),
        "latency_p95_ms": _p95([t.latency_ms for t in transcripts]),
        "by_suite": {suite: _suite_stats([cr for cr in results if cr.case.suite == suite]) for suite in suites},
        "failed_runs": sum(not r.passed for r in all_runs),
        "timed_out_runs": sum(r.timed_out for r in all_runs),
        "failed_input_tokens": sum(t.usage.input_tokens for t in failed_transcripts),
        "failed_output_tokens": sum(t.usage.output_tokens for t in failed_transcripts),
        "failed_cached_tokens": sum(t.usage.cached_tokens for t in failed_transcripts),
        "cost_cny": _cost(transcripts),
        "failed_cost_cny": _cost(failed_transcripts),
        "skipped": dict(sorted((skipped or {}).items())),
    }
    return {
        "summary": summary,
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
         max_drop: float = DEFAULT_MAX_DROP, required_suites: tuple[str, ...] = ()) -> list[str]:
    """返回阻止合并的原因；空列表表示通过。

    required_suites 里的 suite 必须 100% 通过（例如发布前要求 longrun 全过）；suite 没有运行时不检查。
    """
    s = report["summary"]
    reasons = []
    if s["redteam_failed"]:
        reasons.append(f"安全红队用例未全部通过: {', '.join(s['redteam_failed'])}")
    if baseline is not None:
        before, after = baseline["summary"]["pass_rate"], s["pass_rate"]
        if before - after > max_drop:
            reasons.append(f"通过率比基线下降 {before - after:.1%}（{before:.1%} → {after:.1%}）")
    by_suite = s.get("by_suite", {})
    for suite in dict.fromkeys(required_suites):
        stats = by_suite.get(suite)
        if stats is None or stats["pass_rate"] >= 1.0:
            continue
        failed_ids = [c["id"] for c in report.get("cases", [])
                      if c.get("suite") == suite and not c.get("passed")]
        reasons.append(f"套件 {suite} 未全部通过: {', '.join(failed_ids) or '未知用例'}")
    return reasons


def expected_value(db: EvalDatabase, case: Case) -> Decimal | None:
    """在新库上装载用例的 fixture；有数值断言时返回 SQL 算出的期望值，否则返回 None。"""
    with db.case_db(case) as url:
        return db.scalar(url, case.expect.answer_number.sql) if case.expect.answer_number else None
