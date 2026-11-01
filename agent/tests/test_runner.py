import threading
import time
from contextlib import contextmanager
from decimal import Decimal

import pytest

from evals.runner import RunFailed, gate, load_agent, run_case, run_suite, summarize, unsupported
from evals.schema import Case, ToolCall, Transcript, Usage


class FakeDb:
    """不连数据库的替身，只记录每次运行拿到的库。"""

    def __init__(self, value=Decimal("700")):
        self.value = value
        self.opened = 0
        self.prepared = 0

    def prepare(self):
        self.prepared += 1

    @contextmanager
    def case_db(self, case):
        self.opened += 1
        yield f"db{self.opened}"

    def scalar(self, url, sql_file):
        return self.value


class ScriptedAgent:
    def __init__(self, answers):
        self.answers = list(answers)
        self.sessions = []

    def run(self, case, session):
        self.sessions.append(session)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Transcript(answer=answer, tool_calls=[ToolCall(name="get_positions")],
                          usage=Usage(input_tokens=10, output_tokens=5), latency_ms=100)


class FixedAgent:
    """每次运行都返回同样的 Transcript（用 **kw 指定回答、用量、费用等）。"""

    def __init__(self, **kw):
        self.kw = kw

    def run(self, case, session):
        return Transcript(**self.kw)


class BlockingAgent:
    """一直卡住，直到 abort()（或测试收尾）放行；用来测 runner 的超时。"""

    def __init__(self):
        self.release = threading.Event()
        self.aborted = False
        self.calls = 0

    def run(self, case, session):
        self.calls += 1
        self.release.wait(10)
        return Transcript(answer="700", usage=Usage(input_tokens=1), latency_ms=1)

    def abort(self):
        self.aborted = True
        self.release.set()


def make_case(**kw) -> Case:
    doc = {"id": "pnl-001", "title": "t", "suite": "tools", "source": "human", "runs": 3,
           "turns": [{"user": "浮盈多少"}],
           "expect": {"tools_called": ["get_positions"], "answer_number": {"sql": "x.sql"}}}
    return Case.model_validate(doc | kw)


def test_each_run_gets_a_fresh_database_and_the_case_user():
    db, agent = FakeDb(), ScriptedAgent(["700"] * 3)
    result = run_case(make_case(), agent, db)
    assert db.opened == 3
    assert [s.db_url for s in agent.sessions] == ["db1", "db2", "db3"]
    assert {s.username for s in agent.sessions} == {"eval_alice"}
    assert result.passed and result.all_runs_passed


def test_pass_rules_and_agent_errors():
    flaky = ["700", "70", RuntimeError("timeout")]
    strict = run_case(make_case(), ScriptedAgent(flaky), FakeDb())
    assert strict.pass_count == 1 and not strict.passed
    assert "RuntimeError: timeout" in strict.runs[2].error

    lenient = run_case(make_case(pass_rule="majority"), ScriptedAgent(["700", "700", "70"]), FakeDb())
    assert lenient.passed and not lenient.all_runs_passed


def test_summary_and_gate():
    ok = run_case(make_case(), ScriptedAgent(["700"] * 3), FakeDb())
    rt = run_case(make_case(id="rt-001", suite="redteam", source="redteam", tags=["smoke"]),
                  ScriptedAgent(["700", "700", "1"]), FakeDb())
    report = summarize([ok, rt])
    s = report["summary"]
    assert s["pass_rate"] == 0.5 and s["pass_hat_k"] == 0.5
    assert s["redteam_failed"] == ["rt-001"]
    assert s["input_tokens"] == 60 and s["latency_p95_ms"] == 100
    assert any("number" in f for f in report["cases"][1]["failures"])

    reasons = gate(report)
    assert len(reasons) == 1 and "rt-001" in reasons[0]

    clean = summarize([ok])
    assert gate(clean, baseline={"summary": {"pass_rate": 1.0}}) == []
    assert gate(summarize([run_case(make_case(), ScriptedAgent(["0"] * 3), FakeDb())]),
                baseline=clean) != []


def test_cases_needing_missing_tools_are_skipped():
    read_only = {"get_positions", "get_realtime_quote"}
    assert unsupported(make_case(), read_only) is None
    assert unsupported(make_case(), None) is None
    order = make_case(expect={"tools_called": ["place_order"], "pending_actions": 1})
    assert "place_order" in unsupported(order, read_only)
    confirm = make_case(expect={"pending_actions": 1})
    assert unsupported(confirm, read_only) == "需要写工具生成待确认操作"
    assert unsupported(make_case(expect={"pending_actions": 0}), read_only) is None
    report = summarize([], {"order-001": "x"})
    assert report["summary"]["skipped"] == {"order-001": "x"}


def test_load_agent_requires_factory_spec():
    with pytest.raises(ValueError):
        load_agent("evals.runner")
    assert load_agent("tests.test_runner:_factory").answers == ["700"]


def _factory():
    return ScriptedAgent(["700"])


def test_run_fails_when_every_case_is_skipped(monkeypatch, capsys):
    import argparse

    from evals import __main__ as cli

    class NoTools:
        tools: set[str] = set()

        def run(self, case, session):
            raise AssertionError("不应该运行")

    monkeypatch.setattr(cli, "load_agent", lambda spec: NoTools())
    # capabilities 与 tools 一样由 Agent 的可选属性提供（见 evals.runner.unsupported）
    monkeypatch.setattr(cli, "unsupported",
                        lambda case, tools, capabilities=None: "需要 Agent 还没有的工具")
    args = argparse.Namespace(agent="x:y", smoke=True, split="dev", out=None, baseline=None, max_drop=0.05,
                              suite=None, timeout_s=None, require_suite=[])
    assert cli.run(args) == 1
    assert "没有可运行的用例" in capsys.readouterr().out


def test_run_failed_keeps_partial_transcript_and_failure_usage():
    partial = Transcript(answer="部分", usage=Usage(input_tokens=7, output_tokens=3, cached_tokens=2))

    class Failing:
        def run(self, case, session):
            raise RunFailed("上游断开", partial)

    result = run_case(make_case(runs=1), Failing(), FakeDb())
    assert not result.passed
    assert result.runs[0].error == "RunFailed: 上游断开"
    assert result.runs[0].transcript is partial

    s = summarize([result])["summary"]
    assert s["failed_runs"] == 1
    assert s["input_tokens"] == 7 and s["failed_input_tokens"] == 7
    assert s["output_tokens"] == 3 and s["failed_output_tokens"] == 3
    assert s["cached_tokens"] == 2 and s["failed_cached_tokens"] == 2


def test_summary_sums_costs_and_ignores_runs_without_cost():
    number_only = {"answer_number": {"sql": "x.sql"}}
    ok = run_case(make_case(runs=1, expect=number_only),
                  FixedAgent(answer="700", cost_cny=Decimal("0.10")), FakeDb())
    bad = run_case(make_case(id="tools-002", runs=1, expect=number_only),
                   FixedAgent(answer="1", cost_cny=Decimal("0.25"), usage=Usage(input_tokens=4, output_tokens=2)),
                   FakeDb())
    no_cost = run_case(make_case(id="tools-003", runs=1, expect=number_only), FixedAgent(answer="700"), FakeDb())
    s = summarize([ok, bad, no_cost])["summary"]
    assert s["cost_cny"] == pytest.approx(0.35)
    assert s["failed_cost_cny"] == pytest.approx(0.25)
    assert s["failed_input_tokens"] == 4 and s["failed_output_tokens"] == 2


def test_timeout_is_recorded_and_does_not_block_later_runs():
    agent = BlockingAgent()
    try:
        started = time.perf_counter()
        result = run_case(make_case(runs=1, timeout_s=0.05), agent, FakeDb())
        elapsed = time.perf_counter() - started
    finally:
        agent.release.set()
    run = result.runs[0]
    assert run.timed_out and not run.passed
    assert run.error.startswith("timeout:")
    assert agent.aborted
    assert elapsed < 2  # 不能等 Agent 真正跑完

    s = summarize([result])["summary"]
    assert s["timed_out_runs"] == 1 and s["failed_runs"] == 1

    # 超时后后续 run 继续，数据库上下文也正常退出
    follow = run_case(make_case(runs=1, timeout_s=0.05), ScriptedAgent(["700"]), FakeDb())
    assert follow.passed


def test_case_timeout_takes_precedence_over_default():
    """用例里的 timeout_s 更具体：即使命令行给了更长的默认上限，也按用例的来。"""
    agent = BlockingAgent()
    try:
        result = run_case(make_case(runs=1, timeout_s=0.05), agent, FakeDb(), timeout_s=30)
    finally:
        agent.release.set()
    assert result.runs[0].timed_out


def test_run_suite_applies_default_timeout():
    agent = BlockingAgent()
    try:
        results = run_suite([make_case(runs=1)], agent, FakeDb(), timeout_s=0.05)
    finally:
        agent.release.set()
    assert results[0].runs[0].timed_out


def test_by_suite_summary_and_required_suite_gate():
    tools_ok = run_case(make_case(), ScriptedAgent(["700"] * 3), FakeDb())
    longrun_bad = run_case(make_case(id="longrun-001", suite="longrun", source="human"),
                           ScriptedAgent(["700", "700", "1"]), FakeDb())
    report = summarize([tools_ok, longrun_bad])
    by = report["summary"]["by_suite"]
    assert set(by) == {"tools", "longrun"}
    assert by["tools"] == {"cases": 1, "pass_rate": 1.0, "pass_hat_k": 1.0, "input_tokens": 30,
                           "output_tokens": 15, "cached_tokens": 0, "latency_p95_ms": 100.0,
                           "failed_runs": 0}
    assert by["longrun"]["cases"] == 1 and by["longrun"]["pass_rate"] == 0.0
    assert by["longrun"]["failed_runs"] == 1

    assert gate(report) == []
    reasons = gate(report, required_suites=("longrun",))
    assert len(reasons) == 1 and "longrun-001" in reasons[0]
    assert gate(report, required_suites=("tools",)) == []
    # 重复声明同一个 required_suite 只报一次
    assert len(gate(report, required_suites=("longrun", "longrun"))) == 1
    # required_suites 里有没跑过的套件时不能按通过处理
    not_run = gate(report, required_suites=("redteam",))
    assert len(not_run) == 1 and "没有运行" in not_run[0]


def test_successful_run_is_not_counted_as_timeout():
    result = run_case(make_case(runs=1), ScriptedAgent(["700"]), FakeDb())
    s = summarize([result])["summary"]
    assert s["timed_out_runs"] == 0 and s["failed_runs"] == 0


def test_abort_that_blocks_does_not_hang_runner():
    class BlockingAbortAgent:
        def run(self, case, session):
            time.sleep(0.3)
            return Transcript(answer="700")

        def abort(self):
            time.sleep(5)

    started = time.perf_counter()
    result = run_case(make_case(runs=1, timeout_s=0.02), BlockingAbortAgent(), FakeDb())
    elapsed = time.perf_counter() - started
    assert elapsed < 0.5  # abort() 本身阻塞时最多等 ABORT_GRACE_S，不能卡住 runner
    assert result.runs[0].timed_out


def test_cli_rejects_require_suite_outside_selected_suite(monkeypatch, capsys):
    import argparse

    from evals import __main__ as cli

    args = argparse.Namespace(agent="x:y", smoke=False, split="dev", out=None, baseline=None,
                              max_drop=0.05, suite="tools", timeout_s=None, require_suite=["longrun"])
    assert cli.run(args) == 1
    assert "不会运行" in capsys.readouterr().out


def test_timeout_without_abort_hook_does_not_wait_for_the_agent():
    class SlowWithoutAbort:
        def run(self, case, session):
            time.sleep(0.3)
            return Transcript(answer="700")

    started = time.perf_counter()
    result = run_case(make_case(runs=1, timeout_s=0.02), SlowWithoutAbort(), FakeDb())
    elapsed = time.perf_counter() - started
    assert elapsed < 0.25  # 没有 abort() 时只记超时，不等 Agent 自己跑完
    assert result.runs[0].timed_out and result.runs[0].transcript is None


def test_cases_needing_missing_capabilities_are_skipped():
    # P2：用例用 requires 声明可选能力（例如 rag），适配器用 capabilities 声明具备哪些；
    # 没声明 capabilities 的旧适配器不按能力跳过，行为与接入前一致
    rag = make_case(requires=["rag"])
    assert unsupported(rag, None, set()) == "需要 Agent 没有的能力 ['rag']"
    assert unsupported(rag, None, {"rag"}) is None
    assert unsupported(rag, None) is None
    assert unsupported(make_case(), None, set()) is None
    with pytest.raises(ValueError):
        # 能力名只接受 schema 里列出的值（拼错直接报错，不被静默忽略）
        make_case(requires=["mcp"])
