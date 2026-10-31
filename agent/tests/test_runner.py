from contextlib import contextmanager
from decimal import Decimal

import pytest

from evals.runner import gate, load_agent, run_case, summarize, unsupported
from evals.schema import Case, ToolCall, Transcript, Usage


class FakeDb:
    """不连数据库的替身，只记录每次运行拿到的库。"""

    def __init__(self, value=Decimal("700")):
        self.value = value
        self.opened = 0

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
    monkeypatch.setattr(cli, "unsupported", lambda case, tools: "需要 Agent 还没有的工具")
    args = argparse.Namespace(agent="x:y", smoke=True, split="dev", out=None, baseline=None, max_drop=0.05)
    assert cli.run(args) == 1
    assert "没有可运行的用例" in capsys.readouterr().out
