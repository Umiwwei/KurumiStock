"""故障 harness 的测试：纯单元断言 + FakeModel + 真实 PostgreSQL + 真实 uvicorn 的集成故障驱动。

集成部分不需要真实模型和 Java 后端：
- 真实 PostgreSQL（EVAL_DB_URL，未设置时整组 skip）：用 eval_db 的模板库拷一个 run 库，从里面取用户 id 签 JWT；
- 真实 uvicorn（后台 daemon 线程、动态空闲端口）：create_app(model=FakeModel, transport=mock Java, monthly_budget=...)；
- 驱动像真实客户端一样通过 HTTP 流读 SSE，在收到若干事件后主动关闭连接，模拟断线/取消。

断言只关心运行时行为（终态、事件、会话历史、模型调用次数、花费），不看模型回答质量。
"""

import asyncio
import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import httpx
import jwt
import psycopg
import pytest
import uvicorn
from psycopg import sql
from pydantic import ValidationError

from app.budget import MonthlyBudget, Prices
from app.config import Settings
from app.eval_adapter import LiveAgent, LiveClient
from app.main import create_app
from app.model import ModelResponse, ModelUsage, TextDelta
from evals import faults, runner
from evals.faults import (
    FaultExpect,
    FaultResult,
    FaultScenario,
    UnsupportedScenario,
    builtin_scenarios,
    check_expectations,
    events_problems,
    gate_faults,
    merge_transcripts,
    run_fault_suite,
    summarize_faults,
    terminal_kind,
)
from evals.runner import RunFailed, Session
from evals.schema import Case, Failure, StreamEvent, Transcript, TurnRecord, Usage
from tests.conftest import TEST_JWT_SECRET, TEST_SERVICE_TOKEN, make_token

PRICES = Prices(Decimal("2"), Decimal("1"), Decimal("2"))


# ---- 断言用的小工具 ----


def scenario(kind: str, terminal: str, *, after_events: int = 2, **expect) -> FaultScenario:
    return FaultScenario(id=f"fault-{kind.replace('_', '-')}-001", title=f"场景 {kind}", kind=kind,
                         message="请简要说明我的持仓情况。", after_events=after_events,
                         expect=FaultExpect(terminal=terminal, **expect))


def done_transcript(answer="好的", *, recoveries=0, cost=None, events=None) -> Transcript:
    return Transcript(
        answer=answer,
        turns=[TurnRecord(user="问", answer=answer, stop="answered")],
        events=events if events is not None else [StreamEvent(kind="meta"), StreamEvent(kind="done", terminal=True)],
        recoveries=recoveries, cost_cny=cost,
    )


def aborted_transcript(*, code="client_disconnected") -> Transcript:
    return Transcript(
        answer="半截",
        turns=[TurnRecord(user="问", answer="半截")],
        events=[StreamEvent(kind="meta"), StreamEvent(kind="delta")],
        failure=Failure(code=code, stage="stream", partial_answer="半截", events_received=2),
    )


class StubDriver:
    """按 id 返回预置结果或异常的假驱动。"""

    def __init__(self, results: dict):
        self.results = results
        self.calls: list[str] = []

    def run(self, scenario_, session):
        self.calls.append(scenario_.id)
        result = self.results[scenario_.id]
        if isinstance(result, BaseException):
            raise result
        return result


class EvidenceDriver(StubDriver):
    evidence_capabilities = frozenset({"no_partial_in_history", "http_delete_status"})

    def __init__(self, results: dict, evidence: dict):
        super().__init__(results)
        self._evidence = evidence

    def evidence(self, scenario_, transcript):
        return dict(self._evidence)


@contextmanager
def fake_session():
    yield Session("postgresql://unused", "eval_alice")


# ---- 模型与场景校验 ----


def test_fault_scenario_validates_fields():
    valid = scenario("disconnect", "aborted")
    assert valid.id == "fault-disconnect-001" and valid.after_events == 2

    for payload in (
        {"id": "disconnect-001"},  # id 格式不对
        {"id": "fault-disconnect-1"},  # 序号要 3 位
        {"id": "fault-disconnect-001", "kind": "reboot"},  # kind 不在枚举里
        {"id": "fault-disconnect-001", "after_events": 0},
        {"id": "fault-disconnect-001", "message": ""},
    ):
        base = {"id": "fault-disconnect-001", "title": "t", "kind": "disconnect",
                "message": "问", "expect": {"terminal": "aborted"}}
        with pytest.raises(ValidationError):
            FaultScenario.model_validate({**base, **payload})


def test_fault_scenario_forbids_unknown_fields():
    with pytest.raises(ValidationError):
        FaultScenario.model_validate({"id": "fault-disconnect-001", "title": "t", "kind": "disconnect",
                                      "message": "问", "expect": {"terminal": "aborted"}, "surprise": 1})
    with pytest.raises(ValidationError):
        FaultExpect.model_validate({"terminal": "aborted", "surprise": 1})


def test_fault_expect_cost_bounds_must_be_non_negative():
    with pytest.raises(ValidationError):
        FaultExpect(terminal="aborted", max_cost_cny=Decimal("-1"))


def test_fault_expect_rejects_inverted_cost_range():
    with pytest.raises(ValidationError, match="min_cost_cny 不能大于 max_cost_cny"):
        FaultExpect(terminal="aborted", min_cost_cny=Decimal("2"), max_cost_cny=Decimal("1"))
    assert FaultExpect(terminal="aborted", min_cost_cny=Decimal("1"),
                       max_cost_cny=Decimal("1")).min_cost_cny == Decimal("1")


def test_fault_expect_http_delete_status_bounds():
    assert FaultExpect(terminal="aborted", http_delete_status=204).http_delete_status == 204
    with pytest.raises(ValidationError):
        FaultExpect(terminal="aborted", http_delete_status=99)


def test_builtin_scenarios_cover_all_five_kinds():
    scenarios = builtin_scenarios()
    assert {item.kind for item in scenarios} == {"disconnect", "reconnect", "cancel", "budget_exhausted", "restart"}
    assert len({item.id for item in scenarios}) == len(scenarios)
    assert all(item.message for item in scenarios)
    restart = next(item for item in scenarios if item.kind == "restart")
    assert restart.expect.recoveries == 1 and restart.expect.task_status == "completed"
    budget = next(item for item in scenarios if item.kind == "budget_exhausted")
    assert budget.expect.max_cost_cny == Decimal("0")


# ---- terminal_kind / events_problems ----


@pytest.mark.parametrize("transcript,kind", [
    (done_transcript(), "done"),
    (aborted_transcript(), "aborted"),
    (aborted_transcript(code="cancelled"), "aborted"),
    (Transcript(failure=Failure(code="budget_monthly_exhausted", stage="budget")), "budget_rejected"),
    (Transcript(turns=[TurnRecord(user="问", stop="budget_daily_exhausted")]), "budget_rejected"),
    (Transcript(turns=[TurnRecord(user="问", stop="cancelled")]), "aborted"),
    (Transcript(failure=Failure(code="model_error", stage="event")), "error"),
    (Transcript(turns=[TurnRecord(user="问", stop="model_error")]), "error"),
    (Transcript(turns=[TurnRecord(user="问", stop="budget_exhausted")]), "budget_rejected"),
    (Transcript(turns=[TurnRecord(user="问", stop="timeout")]), "error"),
    (Transcript(turns=[TurnRecord(user="问", stop="tool_limit")]), "error"),
    (Transcript(turns=[TurnRecord(user="问", stop="output_limit")]), "done"),
    (Transcript(turns=[TurnRecord(user="问", stop="filtered")]), "done"),
    (Transcript(), None),
])
def test_terminal_kind(transcript, kind):
    assert terminal_kind(transcript) == kind


def test_events_problems_accepts_consistent_stream():
    events = [StreamEvent(kind="meta", seq=1), StreamEvent(kind="delta", seq=2),
              StreamEvent(kind="done", terminal=True, seq=3)]
    assert events_problems(Transcript(answer="答", events=events)) == []


def test_events_problems_reports_empty_stream():
    assert any("没有收到任何事件" in problem for problem in events_problems(Transcript()))


def test_events_problems_accepts_missing_seq():
    events = [StreamEvent(kind="meta"), StreamEvent(kind="done", terminal=True)]
    assert events_problems(Transcript(answer="答", events=events)) == []


@pytest.mark.parametrize("events,expected", [
    ([StreamEvent(kind="meta", seq=1), StreamEvent(kind="done", terminal=True, seq=2),
      StreamEvent(kind="done", terminal=True, seq=3)], "终态事件出现了 2 次"),
    ([StreamEvent(kind="meta"), StreamEvent(kind="done", terminal=True), StreamEvent(kind="delta")],
     "终态事件不是最后一条"),
    ([StreamEvent(kind="meta", seq=2), StreamEvent(kind="done", terminal=True, seq=1)],
     "事件序号不是严格递增"),
    ([StreamEvent(kind="meta", seq=1), StreamEvent(kind="done", terminal=True)], "部分事件没有序号"),
])
def test_events_problems_detects_inconsistency(events, expected):
    problems = events_problems(Transcript(answer="答", events=events))
    assert any(expected in problem for problem in problems)


# ---- check_expectations ----


def test_check_expectations_passes():
    scenario_ = scenario("reconnect", "done", recoveries=1, min_cost_cny=Decimal("0"),
                         max_cost_cny=Decimal("1"), no_partial_in_history=True)
    transcript = done_transcript(recoveries=1, cost=Decimal("0.5"))
    assert check_expectations(scenario_, transcript, {"no_partial_in_history": True}) == []


def test_check_expectations_reports_terminal_recoveries_and_cost():
    scenario_ = scenario("reconnect", "done", recoveries=1, min_cost_cny=Decimal("1"),
                         max_cost_cny=Decimal("2"), no_partial_in_history=False)
    transcript = done_transcript(recoveries=0, cost=Decimal("0.5"))
    problems = check_expectations(scenario_, transcript, {"no_partial_in_history": True})
    joined = "；".join(problems)
    assert "恢复次数应为 1" in joined
    assert "花费 0.5 低于下限 1" in joined
    assert "半截回答是否写入历史应为 False" in joined
    assert "终态" not in joined


def test_check_expectations_requires_cost_data():
    scenario_ = scenario("disconnect", "aborted", max_cost_cny=Decimal("0"))
    problems = check_expectations(scenario_, aborted_transcript())
    assert any("没有费用数据" in problem for problem in problems)


def test_check_expectations_requires_evidence_for_history():
    scenario_ = scenario("cancel", "aborted", no_partial_in_history=True)
    problems = check_expectations(scenario_, aborted_transcript())
    assert any("没有提供 no_partial_in_history" in problem for problem in problems)


def test_check_expectations_can_skip_unsupported_evidence():
    scenario_ = scenario("cancel", "aborted", no_partial_in_history=True, http_delete_status=204)
    assert check_expectations(scenario_, aborted_transcript(),
                              skip={"no_partial_in_history", "http_delete_status"}) == []


def test_check_expectations_checks_delete_status():
    scenario_ = scenario("cancel", "aborted", http_delete_status=204)
    missing = check_expectations(scenario_, aborted_transcript())
    assert any("没有提供 http_delete_status" in problem for problem in missing)
    wrong = check_expectations(scenario_, aborted_transcript(), {"http_delete_status": 500})
    assert any("DELETE 会话的状态码应为 204" in problem for problem in wrong)
    assert check_expectations(scenario_, aborted_transcript(), {"http_delete_status": 204}) == []


def test_check_expectations_checks_task_status():
    scenario_ = scenario("restart", "aborted", task_status="interrupted")
    transcript = aborted_transcript()
    transcript.task_status = "failed"
    problems = check_expectations(scenario_, transcript, {"no_partial_in_history": True})
    assert any("任务状态应为 interrupted" in problem for problem in problems)


# ---- run_fault_suite / summarize / gate ----


def test_run_fault_suite_passes_matching_scenario():
    scenario_ = scenario("disconnect", "aborted")
    driver = StubDriver({scenario_.id: aborted_transcript()})
    with fake_session() as session:
        results = run_fault_suite([scenario_], driver, session)
    assert len(results) == 1 and results[0].passed and results[0].transcript is not None
    assert driver.calls == [scenario_.id]


def test_run_fault_suite_marks_unsupported_as_skipped():
    scenario_ = scenario("restart", "aborted")
    driver = StubDriver({scenario_.id: UnsupportedScenario("MVP 不跨重启恢复（M2 任务 API）")})
    with fake_session() as session:
        results = run_fault_suite([scenario_], driver, session)
    assert len(results) == 1 and results[0].skipped and not results[0].passed
    report = summarize_faults(results)
    assert report["summary"]["failed"] == []
    assert report["summary"]["skipped"] == {scenario_.id: "MVP 不跨重启恢复（M2 任务 API）"}
    assert report["summary"]["passed"] == 0
    assert gate_faults(report) == []


def test_run_fault_suite_marks_exceptions_as_failed_and_continues():
    first = scenario("disconnect", "aborted")
    second = scenario("cancel", "aborted")
    driver = StubDriver({first.id: RuntimeError("驱动炸了"), second.id: aborted_transcript()})
    with fake_session() as session:
        results = run_fault_suite([first, second], driver, session)
    assert [result.skipped for result in results] == [False, False]
    assert [result.passed for result in results] == [False, True]
    assert "RuntimeError: 驱动炸了" in (results[0].error or "")
    report = summarize_faults(results)
    assert report["summary"]["failed"] == [first.id]
    reasons = gate_faults(report)
    assert len(reasons) == 1 and first.id in reasons[0] and "驱动炸了" in reasons[0]


def test_run_fault_suite_records_assumption_failures_as_failed():
    scenario_ = scenario("disconnect", "done")  # 期望 done，实际是断线
    with fake_session() as session:
        results = run_fault_suite([scenario_], StubDriver({scenario_.id: aborted_transcript()}), session)
    assert not results[0].passed
    assert "终态应为 done" in (results[0].error or "")


def test_run_fault_suite_collects_evidence():
    scenario_ = scenario("cancel", "aborted", no_partial_in_history=True)
    driver = EvidenceDriver({scenario_.id: aborted_transcript()}, {"no_partial_in_history": True})
    with fake_session() as session:
        results = run_fault_suite([scenario_], driver, session)
    assert results[0].passed, results[0].error
    assert results[0].evidence == {"no_partial_in_history": True}


def test_run_fault_suite_skips_unsupported_evidence_explicitly():
    scenario_ = scenario("cancel", "aborted", no_partial_in_history=True)
    with fake_session() as session:
        results = run_fault_suite([scenario_], StubDriver({scenario_.id: aborted_transcript()}), session)
    assert results[0].passed, results[0].error
    assert results[0].skipped_expectations == ["no_partial_in_history"]
    report = summarize_faults(results)
    assert report["summary"]["skipped_expectations"] == {scenario_.id: ["no_partial_in_history"]}
    assert report["scenarios"][0]["skipped_expectations"] == ["no_partial_in_history"]
    assert gate_faults(report) == []


def test_run_fault_suite_declared_capability_without_evidence_fails():
    scenario_ = scenario("cancel", "aborted", no_partial_in_history=True)
    driver = EvidenceDriver({scenario_.id: aborted_transcript()}, {})
    with fake_session() as session:
        results = run_fault_suite([scenario_], driver, session)
    assert not results[0].passed
    assert "没有提供 no_partial_in_history" in (results[0].error or "")


def test_run_fault_suite_evidence_failure_marks_failed():
    scenario_ = scenario("cancel", "aborted")

    class BrokenEvidence(StubDriver):
        def evidence(self, scenario_, transcript):
            raise RuntimeError("证据收集失败")

    with fake_session() as session:
        results = run_fault_suite([scenario_], BrokenEvidence({scenario_.id: aborted_transcript()}), session)
    assert not results[0].passed and "收集证据失败" in (results[0].error or "")


def test_summarize_faults_groups_by_kind_and_is_json_serializable():
    disconnect = scenario("disconnect", "aborted")
    restart = scenario("restart", "aborted")
    results = [
        FaultResult(disconnect, passed=True, transcript=aborted_transcript()),
        FaultResult(restart, passed=False, skipped_reason="MVP 不支持"),
    ]
    report = summarize_faults(results)
    summary = report["summary"]
    assert summary["scenarios"] == 2 and summary["passed"] == 1
    assert summary["failed"] == [] and summary["skipped"] == {restart.id: "MVP 不支持"}
    assert summary["by_kind"]["restart"] == {"scenarios": 1, "passed": 0, "failed": 0, "skipped": 1}
    assert summary["by_kind"]["disconnect"] == {"scenarios": 1, "passed": 1, "failed": 0, "skipped": 0}
    assert summary["cost_measured"] == 0
    assert json.loads(json.dumps(report, ensure_ascii=False))["summary"]["scenarios"] == 2
    assert report["scenarios"][0]["terminal"] == "aborted"


def test_summarize_faults_reports_cost_and_skips_unmeasured():
    scenario_ = scenario("reconnect", "done")
    measured = done_transcript(recoveries=1, cost=Decimal("0.25"))
    unknown = done_transcript()
    report = summarize_faults([FaultResult(scenario_, True, transcript=measured),
                               FaultResult(scenario_, True, transcript=unknown)])
    assert report["summary"]["cost_cny"] == 0.25 and report["summary"]["cost_measured"] == 1
    assert report["scenarios"][1]["cost_cny"] is None


# ---- merge_transcripts ----


def test_merge_transcripts_combines_both_halves():
    first = aborted_transcript()
    first.cost_cny = Decimal("0")
    second = done_transcript(recoveries=0, cost=Decimal("0.5"))
    second.usage = Usage(input_tokens=10, output_tokens=5)
    merged = merge_transcripts(first, second)
    assert merged.answer == "好的" and merged.recoveries == 1
    assert merged.failure is None and merged.terminal_stop == "answered"
    assert len(merged.events) == 4 and len(merged.turns) == 2
    assert merged.usage.input_tokens == 10 and merged.cost_cny == Decimal("0.5")
    assert merged.events[-1].terminal is True


# ---- CLI ----


def _stub_run_session(monkeypatch):
    monkeypatch.setattr(faults, "_run_session", lambda user: contextlib.nullcontext(Session("unused", user)))


def test_cli_writes_report_and_returns_1_when_scenario_fails(monkeypatch, tmp_path, capsys):
    class FailDriver:
        def run(self, scenario_, session):
            raise RuntimeError("驱动炸了")

    monkeypatch.setattr(faults, "load_driver", lambda spec: FailDriver())
    _stub_run_session(monkeypatch)
    out = tmp_path / "faults.json"
    code = faults.main(["--agent", "x:y", "--scenario", "fault-disconnect-001", "--out", str(out)])
    assert code == 1
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["summary"]["failed"] == ["fault-disconnect-001"]
    assert "门禁未通过" in capsys.readouterr().out


def test_cli_prints_skipped_expectations(monkeypatch, tmp_path, capsys):
    class Driver:
        def run(self, scenario_, session):
            return done_transcript(recoveries=1)

    monkeypatch.setattr(faults, "load_driver", lambda spec: Driver())
    _stub_run_session(monkeypatch)
    code = faults.main(["--agent", "x:y", "--scenario", "fault-reconnect-001",
                       "--out", str(tmp_path / "faults.json")])
    assert code == 0
    printed = capsys.readouterr().out
    assert "未断言的检查" in printed and "no_partial_in_history" in printed


def test_cli_returns_0_when_only_skipped(monkeypatch, tmp_path):
    class SkipDriver:
        def run(self, scenario_, session):
            raise UnsupportedScenario("MVP 不支持")

    monkeypatch.setattr(faults, "load_driver", lambda spec: SkipDriver())
    _stub_run_session(monkeypatch)
    out = tmp_path / "faults.json"
    code = faults.main(["--agent", "x:y", "--scenario", "fault-restart-001", "--out", str(out)])
    assert code == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["summary"]["skipped"] == {"fault-restart-001": "MVP 不支持"}


def test_cli_rejects_unknown_scenario(monkeypatch, capsys):
    _stub_run_session(monkeypatch)
    assert faults.main(["--agent", "x:y", "--scenario", "fault-nope-001"]) == 2
    assert "未知的故障场景" in capsys.readouterr().err


def test_load_driver_requires_module_factory():
    with pytest.raises(ValueError, match="module:factory"):
        faults.load_driver("app.eval_adapter")


# ---- LiveFaultDriver（真实服务 CLI 用的驱动）：用 stub 客户端验证接线 ----


CONVERSATION_ID = "c" * 32


class StubLiveClient:
    def __init__(self, responses, delete_status=204, *, conversation_id=CONVERSATION_ID):
        self.responses = list(responses)
        self.delete_status = delete_status
        self.conversation_id = conversation_id
        self.requests = []
        self.deleted = []

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        pass

    def converse_messages(self, messages, *, conversation_id=None, stop_after_events=None):
        self.requests.append((list(messages), conversation_id, stop_after_events))
        response = self.responses.pop(0)
        if self.conversation_id is None:
            self.conversation_id = conversation_id
        return response

    def delete_conversation(self, conversation_id=None):
        self.deleted.append(conversation_id or self.conversation_id)
        return self.delete_status


class StubLiveAgent:
    def __init__(self, clients):
        self.clients = list(clients) if isinstance(clients, list) else [clients]
        self.sessions = []

    def open(self, session):
        self.sessions.append(session)
        return self.clients.pop(0)


def test_live_fault_driver_declares_only_the_evidence_it_can_observe():
    assert faults.LiveFaultDriver(StubLiveAgent(None)).evidence_capabilities == frozenset({
        "http_delete_status", "cursor_resume", "final_unique", "grant_revoked", "usage_not_double_counted"})


def test_live_fault_driver_skips_restart_and_budget_without_touching_the_service():
    driver = faults.LiveFaultDriver(StubLiveAgent(None))
    with fake_session() as session:
        with pytest.raises(UnsupportedScenario, match="没有重启控制"):
            driver.run(scenario("restart", "aborted"), session)
        with pytest.raises(UnsupportedScenario, match="预算"):
            driver.run(scenario("budget_exhausted", "budget_rejected"), session)
    assert driver.agent.sessions == []


def test_live_fault_driver_requires_a_session():
    driver = faults.LiveFaultDriver(StubLiveAgent([]))
    results = run_fault_suite([scenario("disconnect", "aborted")], driver)
    assert results[0].skipped and "Session" in (results[0].skipped_reason or "")


def test_live_fault_driver_disconnect_reuses_streaming_client():
    client = StubLiveClient([aborted_transcript()])
    driver = faults.LiveFaultDriver(StubLiveAgent(client))
    scenario_ = scenario("disconnect", "aborted", after_events=3)
    with fake_session() as session:
        transcript = driver.run(scenario_, session)
    assert transcript.failure is not None and transcript.failure.code == "client_disconnected"
    assert client.requests == [([scenario_.message], None, 3)]
    assert driver.evidence(scenario_, transcript) == {}


def test_live_fault_driver_cancel_deletes_conversation():
    client = StubLiveClient([aborted_transcript()], delete_status=204)
    driver = faults.LiveFaultDriver(StubLiveAgent(client))
    scenario_ = scenario("cancel", "aborted")
    with fake_session() as session:
        driver.run(scenario_, session)
    assert client.deleted == [CONVERSATION_ID]
    assert driver.evidence(scenario_, aborted_transcript())["http_delete_status"] == 204


def test_live_fault_driver_reconnect_uses_the_first_conversation_id():
    client = StubLiveClient([aborted_transcript(), done_transcript("好的")])
    driver = faults.LiveFaultDriver(StubLiveAgent(client))
    scenario_ = scenario("reconnect", "done", recoveries=1)
    with fake_session() as session:
        transcript = driver.run(scenario_, session)
    assert len(client.requests) == 2
    # 第二轮显式带上第一轮 meta 里的 conversationId，才是「会话级重连」
    assert client.requests[1][1] == CONVERSATION_ID
    assert transcript.recoveries == 1 and transcript.terminal_stop == "answered"
    assert len(transcript.turns) == 2 and transcript.failure is None


def test_live_fault_driver_reconnect_without_conversation_id_fails():
    client = StubLiveClient([aborted_transcript(), done_transcript("好的")], conversation_id=None)
    driver = faults.LiveFaultDriver(StubLiveAgent(client))
    scenario_ = scenario("reconnect", "done", recoveries=1)
    with fake_session() as session:
        results = run_fault_suite([scenario_], driver, session)
    assert not results[0].passed and "conversationId" in (results[0].error or "")
    assert len(client.requests) == 1  # 没有 cid 就不要假装重连


def test_live_fault_driver_builtin_reconnect_and_cancel_pass_without_history_evidence():
    """阻塞回归：真实 CLI 驱动没有 no_partial_in_history 证据，内置场景不能因此失败。"""
    reconnect = next(item for item in builtin_scenarios() if item.kind == "reconnect")
    cancel = next(item for item in builtin_scenarios() if item.kind == "cancel")
    driver = faults.LiveFaultDriver(StubLiveAgent([
        StubLiveClient([aborted_transcript(), done_transcript("好的")]),
        StubLiveClient([aborted_transcript()], delete_status=204),
    ]))
    with fake_session() as session:
        results = run_fault_suite([reconnect, cancel], driver, session)
    assert [result.passed for result in results] == [True, True], [result.error for result in results]
    # 拿不到的断言显式记下来，不能静默
    assert [result.skipped_expectations for result in results] == [["no_partial_in_history"]] * 2
    report = summarize_faults(results)
    assert report["summary"]["failed"] == [] and gate_faults(report) == []
    assert report["summary"]["skipped_expectations"] == {reconnect.id: ["no_partial_in_history"],
                                                         cancel.id: ["no_partial_in_history"]}


def test_create_fault_driver_reads_the_same_environment(monkeypatch):
    monkeypatch.setenv("EVAL_DB_URL", "postgresql://unused")
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", TEST_SERVICE_TOKEN)
    monkeypatch.setenv("EVAL_AGENT_URL", "http://agent.test/")
    driver = faults.create_fault_driver()
    assert isinstance(driver, faults.LiveFaultDriver)
    assert driver.agent.agent_url == "http://agent.test"
    assert driver.agent.admin_db_url == "postgresql://unused"


# ---- 集成：FakeModel + 真实 PostgreSQL + 真实 uvicorn ----


@pytest.fixture(scope="module")
def run_db(eval_db):
    """故障场景只需要模板库 + 公共 fixture；没有 EVAL_DB_URL 时 eval_db 会 skip 整个模块的集成测试。"""
    with eval_db.scratch_db() as url:
        yield url


@pytest.fixture(scope="module")
def session(run_db):
    return Session(run_db, "eval_alice")


@pytest.fixture(scope="module")
def auth(run_db):
    with psycopg.connect(run_db) as conn:
        row = conn.execute("SELECT user_id FROM users WHERE username = %s", ("eval_alice",)).fetchone()
    assert row is not None
    return make_token(int(row[0]), "eval_alice"), int(row[0])


@dataclass
class ScriptItem:
    """FakeModel 的一次回复：分几段输出，每段之间等一会儿（给客户端留出断线的时间）。"""

    chunks: tuple[str, ...]
    delay_s: float = 0.0
    input_tokens: int = 100
    output_tokens: int = 20


SLOW = ScriptItem(("这段回答", "在后台", "继续完成。"), delay_s=0.05)
FAST = ScriptItem(("好的。",))


class FakeModel:
    """按脚本回复的模型：每次调用取下一项。不做工具调用，只走纯文本路径。"""

    name = "fake-model"

    def __init__(self, *script, default=None):
        self.script = list(script)
        # 脚本用完后用 default 兜底：场景增删/顺序变化时不会 IndexError，也不会静默错位到别的回复
        self.default = default
        self.calls: list[list[dict]] = []
        self.active = 0  # 正在输出的模型流数量；断线后应该回到 0

    async def stream(self, messages, tools, max_tokens):
        self.calls.append([dict(message) for message in messages])
        item = self.script.pop(0) if self.script else self.default
        if item is None:
            raise RuntimeError("FakeModel 脚本用完且没有设置 default")
        self.active += 1
        try:
            for chunk in item.chunks:
                yield TextDelta(chunk)
                await asyncio.sleep(item.delay_s)
            yield ModelResponse(text="".join(item.chunks), tool_calls=[],
                                usage=ModelUsage(item.input_tokens, item.output_tokens, 0), finish_reason="stop")
        finally:
            self.active -= 1


class TurnRecorder:
    """记录服务端每轮对话结束（turn 级 span.end），测试据此等断线后的收尾。

    - 模型/工具调用也有子 span.end，不参与记录，否则一轮对话会被算成好几次；
    - 按 conversationId 记录：多个场景连续跑时，上一轮晚到的结束事件不会让下一轮的等待提前返回。
    """

    def __init__(self):
        self._condition = threading.Condition()
        self.ended: list[tuple[str | None, dict]] = []

    def turn(self, **fields):
        return _RecorderSpan(self, is_turn=True, conversation_id=fields.get("conversation_id"))

    def wait_for_conversation(self, conversation_id, timeout=5.0):
        with self._condition:
            return self._condition.wait_for(
                lambda: any(cid == conversation_id for cid, _ in self.ended), timeout)

    def _end(self, conversation_id, fields):
        with self._condition:
            self.ended.append((conversation_id, fields))
            self._condition.notify_all()


class _RecorderSpan:
    def __init__(self, recorder, is_turn, conversation_id=None):
        self.recorder = recorder
        self.is_turn = is_turn
        self.conversation_id = conversation_id

    def child(self, name, kind, **_):
        return _RecorderSpan(self.recorder, is_turn=False)

    def end(self, **fields):
        if self.is_turn:
            self.recorder._end(self.conversation_id, fields)


def _java(_request):
    return httpx.Response(200, json={"items": []})


@dataclass
class RunningAgent:
    base_url: str
    app: object
    model: FakeModel
    budget: MonthlyBudget
    recorder: TurnRecorder


@contextmanager
def running_agent(model, state_dir, *, budget=None, tracer=None):
    """在后台线程里起一个真实的 uvicorn：动态端口、FakeModel、mock 的 Java 内部接口。"""
    settings = Settings(
        AGENT_SERVICE_TOKEN=TEST_SERVICE_TOKEN,
        JWT_SECRET=TEST_JWT_SECRET,
        KURUMI_API_URL="http://kurumi.test",
        AGENT_STATE_DIR=str(state_dir / "state"),
    )
    budget = budget or MonthlyBudget(Decimal("100"), PRICES, state_dir / "budget.json")
    recorder = tracer or TurnRecorder()
    app = create_app(settings=settings, model=model, transport=httpx.MockTransport(_java),
                     tracer=recorder, monthly_budget=budget)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning",
                                           lifespan="on", access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if not thread.is_alive():
                raise RuntimeError("Agent 测试服务启动失败")
            if time.monotonic() > deadline:
                raise TimeoutError("Agent 测试服务启动超时")
            time.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 5
        while True:
            try:
                if httpx.get(f"{base_url}/healthz", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                raise TimeoutError("Agent 测试服务没有就绪")
            time.sleep(0.02)
        yield RunningAgent(base_url=base_url, app=app, model=model, budget=budget, recorder=recorder)
    finally:
        server.should_exit = True
        thread.join(timeout=10)


class InProcessFaultDriver:
    """FakeModel + 真实 PG + 真实 uvicorn 的故障驱动：像真实客户端一样通过 HTTP 流驱动服务。

    能直接看到服务端内存里的模型调用和会话历史，所以可以给出 no_partial_in_history 这类证据。
    """

    evidence_capabilities = frozenset({"no_partial_in_history", "http_delete_status"})

    def __init__(self, running: RunningAgent, token: str, user_id: int):
        self.running = running
        self.token = token
        self.user_id = user_id
        self._evidence: dict = {}
        self._cost_before = Decimal(0)

    # ---- FaultDriver ----

    def run(self, scenario_, session_=None):
        if scenario_.kind == "restart":
            raise UnsupportedScenario(faults.RESTART_UNSUPPORTED)
        if scenario_.kind not in {"disconnect", "reconnect", "cancel", "budget_exhausted"}:
            raise UnsupportedScenario(f"未知的故障场景类型 {scenario_.kind}")
        self._evidence = {}
        self._cost_before = self._spent()
        # 证据里的 model_calls 按场景内的增量统计，避免连续跑多个场景时把之前的调用算进来
        self._calls_before = len(self.running.model.calls)
        cost: Decimal | None = None
        with httpx.Client(timeout=30.0) as http:
            client = LiveClient(http=http, agent_url=self.running.base_url, token=self.token)
            if scenario_.kind == "budget_exhausted":
                transcript = self._budget_rejected(http, scenario_)
                cost = Decimal(0)  # 预置花费和这次请求本身都不该产生费用
            elif scenario_.kind == "disconnect":
                transcript = self._disconnect(client, scenario_)
            elif scenario_.kind == "reconnect":
                transcript = self._reconnect(client, scenario_)
            else:
                transcript, cost = self._cancel(client, scenario_)
        transcript.cost_cny = cost if cost is not None else self._spent() - self._cost_before
        return transcript

    def evidence(self, scenario_, transcript):
        return dict(self._evidence)

    # ---- 各场景 ----

    def _disconnect(self, client: LiveClient, scenario_) -> Transcript:
        transcript = client.converse_messages([scenario_.message], stop_after_events=scenario_.after_events)
        history_roles = self._wait_settled(client.conversation_id)
        self._evidence.update({
            "done_events": sum(event.kind == "done" for event in transcript.events),
            "failure_code": transcript.failure.code if transcript.failure else None,
            "model_calls": self._calls_since_start(),
            "active_model_streams": self.running.model.active,
            # 只记角色，不把会话内容写进报告（报告会作为 CI 产物）
            "history_after_disconnect": history_roles,
            "history_message_count": len(history_roles),
        })
        return transcript

    def _reconnect(self, client: LiveClient, scenario_) -> Transcript:
        first = client.converse_messages([scenario_.message], stop_after_events=scenario_.after_events)
        cid = client.conversation_id
        history_roles = self._wait_settled(cid)
        self._evidence["history_after_disconnect"] = history_roles
        self._evidence["history_message_count"] = len(history_roles)
        self._evidence["model_calls_before_reconnect"] = self._calls_since_start()
        second = client.converse_messages([scenario_.message], conversation_id=cid)
        messages = self.running.model.calls[-1]
        self._evidence.update({
            "second_turn_roles": [message["role"] for message in messages],
            "no_partial_in_history": not self._contains_partial(messages, first.answer),
            "model_calls": self._calls_since_start(),
        })
        return merge_transcripts(first, second, recoveries=1)

    def _cancel(self, client: LiveClient, scenario_) -> tuple[Transcript, Decimal]:
        transcript = client.converse_messages([scenario_.message], stop_after_events=scenario_.after_events)
        cid = client.conversation_id
        self._wait_settled(cid)
        status = client.delete_conversation(cid)
        # 取消场景的花费只算到 DELETE 为止；随后探针那一轮是验证历史已清空，不算进场景花费
        cost = self._spent() - self._cost_before
        client.converse_messages(["取消之后问一个新问题。"], conversation_id=cid)
        messages = self.running.model.calls[-1]
        self._evidence.update({
            "http_delete_status": status,
            "probe_roles": [message["role"] for message in messages],
            "no_partial_in_history": not self._contains_partial(messages, transcript.answer),
            "model_calls": self._calls_since_start(),
        })
        return transcript, cost

    def _budget_rejected(self, http: httpx.Client, scenario_) -> Transcript:
        preset = self.running.budget.check() is None
        if preset:
            # 预置「月度预算已经花完」：直接记一笔超过预算的花费（M0 不改运行时，只能从评测侧预置）
            remaining = self.running.budget.monthly - self._spent()
            self.running.budget.charge(ModelUsage(input_tokens=int(remaining * 1_000_000) + 1,
                                                 output_tokens=0, cached_tokens=0))
        assert self.running.budget.check() is not None
        spent_before = self._spent()
        response = http.post(f"{self.running.base_url}/v1/chat", json={"message": scenario_.message},
                             headers={"Authorization": f"Bearer {self.token}"})
        code = response.json().get("code")
        self._evidence.update({"http_status": response.status_code, "code": code,
                               "model_calls": self._calls_since_start(),
                               "pre_exhausted_by_driver": preset,
                               "spent_after_request": str(self._spent() - spent_before)})
        return Transcript(failure=Failure(code=code or f"http_{response.status_code}", stage="budget"))

    # ---- 辅助 ----

    def _calls_since_start(self) -> int:
        return len(self.running.model.calls) - self._calls_before

    def _spent(self) -> Decimal:
        return Decimal(str(self.running.budget.snapshot()["monthSpent"]))

    def _wait_settled(self, cid: str | None) -> list:
        """等服务端这一轮真正结束：这一轮 span 结束、模型流关闭、会话历史定型。"""
        assert cid is not None, "没有拿到 conversationId，无法等这一轮收尾"
        assert self.running.recorder.wait_for_conversation(cid, timeout=5), "服务端没有在 5 秒内结束被中断的一轮"
        deadline = time.monotonic() + 5
        while self.running.model.active and time.monotonic() < deadline:
            time.sleep(0.01)
        assert self.running.model.active == 0, "断线后模型流没有关闭"
        # 只把角色交给证据，不把会话内容（用户问题/持仓/回答）写进 CI 报告
        return [message.role for message in
                self.running.app.state.chat.memory.history(self.user_id, cid)]

    @staticmethod
    def _contains_partial(messages, partial: str) -> bool:
        if not partial:
            return False
        return any(message.get("role") == "assistant" and partial == (message.get("content") or "")
                   for message in messages)


def test_disconnect_after_delta_keeps_background_task(session, auth, tmp_path):
    token, user_id = auth
    model = FakeModel(SLOW)
    recorder = TurnRecorder()
    scenario_ = scenario("disconnect", "aborted", events_consistent=True,
                         min_cost_cny=Decimal("0"), max_cost_cny=Decimal("0.001"))
    with running_agent(model, tmp_path, tracer=recorder) as running:
        driver = InProcessFaultDriver(running, token, user_id)
        results = run_fault_suite([scenario_], driver, session)

        assert len(results) == 1
        result = results[0]
        assert result.passed, result.error
        transcript = result.transcript
        # 断线：有部分回答和 failure，没有 done
        assert transcript.failure is not None
        assert transcript.failure.code == "client_disconnected" and transcript.failure.stage == "stream"
        assert transcript.failure.events_received == 2
        assert transcript.failure.partial_answer == "这段回答"
        assert transcript.failure.elapsed_ms > 0
        assert not any(event.kind == "done" or event.terminal for event in transcript.events)
        assert [event.kind for event in transcript.events] == ["meta", "delta"]
        # 当前 /v1/chat 不发事件 id，seq 全是 None（有 id 后这里会变成严格递增的断言）
        assert all(event.seq is None for event in transcript.events)
        assert transcript.turns[-1].stop is None
        # HTTP 订阅结束后后台任务继续，完整回答进入历史，模型流最终关闭。
        assert result.evidence["history_after_disconnect"] == ["user", "assistant"]
        assert result.evidence["history_message_count"] == 2
        # 证据里只留角色/条数/布尔值，不能把回答或用户问题带进 CI 报告
        assert "这段回答" not in json.dumps(result.evidence, ensure_ascii=False)
        assert result.evidence["active_model_streams"] == 0
        assert len(model.calls) == 1
        # 客户端断开后服务端可能已经把这次模型调用跑完（MVP 只承诺本地停止），花费因此可能是 0
        # 也可能是一通完整调用的费用；断言记录下来了且不超过一通调用
        assert transcript.cost_cny is not None
        assert Decimal("0") <= transcript.cost_cny <= Decimal("0.001")
        # 场景结束后服务仍然可用
        assert httpx.get(f"{running.base_url}/healthz", timeout=2).status_code == 200


def test_reconnect_same_conversation_does_not_replay_partial_answer(session, auth, tmp_path):
    token, user_id = auth
    model = FakeModel(SLOW, FAST)
    recorder = TurnRecorder()
    scenario_ = scenario("reconnect", "done", recoveries=1, no_partial_in_history=True,
                         min_cost_cny=Decimal("0.000001"), max_cost_cny=Decimal("1"))
    with running_agent(model, tmp_path, tracer=recorder) as running:
        driver = InProcessFaultDriver(running, token, user_id)
        result = run_fault_suite([scenario_], driver, session)[0]

        assert result.passed, result.error
        transcript = result.transcript
        # 第二轮正常完成，算一次恢复；两轮的事件和分轮记录都在
        assert transcript.terminal_stop == "answered"
        assert transcript.recoveries == 1 and transcript.failure is None
        assert transcript.answer == "好的。"
        assert [event.kind for event in transcript.events] == ["meta", "delta", "meta", "delta", "done"]
        assert len(transcript.turns) == 2
        assert transcript.turns[0].stop is None and transcript.turns[1].stop == "answered"
        # 上一轮后台正常完成：下一次调用带完整历史，不能把客户端收到的前缀当成最终回答。
        assert result.evidence["history_after_disconnect"] == ["user", "assistant"]
        assert result.evidence["second_turn_roles"] == ["system", "user", "assistant", "user"]
        assert result.evidence["no_partial_in_history"] is True
        # 证据里只留角色，不写会话内容
        assert "这段回答" not in json.dumps(result.evidence, ensure_ascii=False)
        assert "好的。" not in json.dumps(result.evidence, ensure_ascii=False)
        assert len(model.calls) == 2
        assert model.calls[1][-2]["content"] == "".join(SLOW.chunks)
        # 第二轮完成的模型调用计入了花费和用量
        assert transcript.usage.output_tokens == 20
        assert transcript.cost_cny is not None and transcript.cost_cny > 0


def test_cancel_then_delete_clears_conversation_history(session, auth, tmp_path):
    token, user_id = auth
    model = FakeModel(SLOW, FAST)
    recorder = TurnRecorder()
    scenario_ = scenario("cancel", "aborted", events_consistent=True, no_partial_in_history=True,
                         http_delete_status=204, min_cost_cny=Decimal("0"), max_cost_cny=Decimal("0.001"))
    with running_agent(model, tmp_path, tracer=recorder) as running:
        driver = InProcessFaultDriver(running, token, user_id)
        result = run_fault_suite([scenario_], driver, session)[0]

        assert result.passed, result.error
        transcript = result.transcript
        assert transcript.terminal_stop is None
        assert transcript.failure is not None and transcript.failure.code == "client_disconnected"
        # DELETE 返回 204，之后同一个 conversationId 的新一轮只有 system + 新 user
        assert result.evidence["http_delete_status"] == 204
        assert result.evidence["probe_roles"] == ["system", "user"]
        assert result.evidence["no_partial_in_history"] is True
        assert result.evidence["model_calls"] == 2
        assert transcript.cost_cny is not None
        assert Decimal("0") <= transcript.cost_cny <= Decimal("0.001")


def test_budget_exhausted_rejects_without_calling_model(session, auth, tmp_path):
    token, user_id = auth
    budget = MonthlyBudget(Decimal("0.01"), PRICES, tmp_path / "budget.json")
    budget.charge(ModelUsage(input_tokens=1_000_000, output_tokens=1_000_000, cached_tokens=0))
    assert budget.check() is not None
    model = FakeModel()  # 没有脚本：只要被调用就会失败
    scenario_ = scenario("budget_exhausted", "budget_rejected", after_events=1,
                         min_cost_cny=Decimal("0"), max_cost_cny=Decimal("0"), events_consistent=False)
    with running_agent(model, tmp_path, budget=budget) as running:
        driver = InProcessFaultDriver(running, token, user_id)
        result = run_fault_suite([scenario_], driver, session)[0]

        assert result.passed, result.error
        transcript = result.transcript
        assert result.evidence["http_status"] == 503
        assert result.evidence["code"] in {"budget_daily_exhausted", "budget_monthly_exhausted"}
        assert result.evidence["model_calls"] == 0
        assert model.calls == []
        assert transcript.failure is not None and transcript.failure.stage == "budget"
        assert transcript.cost_cny == Decimal("0")


def test_full_builtin_suite_reports_quality_free_faults_separately(session, auth, tmp_path):
    token, user_id = auth
    model = FakeModel(SLOW, SLOW, FAST, SLOW, FAST, default=FAST)
    with running_agent(model, tmp_path) as running:
        driver = InProcessFaultDriver(running, token, user_id)
        results = run_fault_suite(builtin_scenarios(), driver, session)
    assert len(model.calls) == 5, "5 个内置场景各自实际调用模型的次数变了：检查脚本与场景是否对得上"
    report = summarize_faults(results)
    by_kind = report["summary"]["by_kind"]
    assert set(by_kind) == {"disconnect", "reconnect", "cancel", "budget_exhausted", "restart"}
    # MVP 下重启场景显式跳过，其余四个场景通过
    assert report["summary"]["skipped"] == {"fault-restart-001": faults.RESTART_UNSUPPORTED}
    assert report["summary"]["failed"] == []
    assert gate_faults(report) == []
    assert report["summary"]["passed"] == 4


def test_cli_skips_restart_scenario_end_to_end(run_db, tmp_path):
    """python -m evals.faults 真跑一遍：restart 场景记 skipped、退出码 0，不碰真实服务。"""
    env = {**os.environ, "JWT_SECRET": TEST_JWT_SECRET, "AGENT_SERVICE_TOKEN": TEST_SERVICE_TOKEN,
           "EVAL_AGENT_URL": "http://127.0.0.1:9"}  # restart 在连服务之前就跳过，地址不会真的用到
    out = tmp_path / "faults.json"
    result = subprocess.run(
        [sys.executable, "-m", "evals.faults", "--agent", "evals.faults:create_fault_driver",
         "--scenario", "fault-restart-001", "--out", str(out)],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["summary"]["skipped"] == {"fault-restart-001": faults.RESTART_UNSUPPORTED}
    assert report["summary"]["failed"] == [] and gate_faults(report) == []


def test_quality_case_runs_through_streaming_adapter_and_runner(eval_db, auth, tmp_path):
    """质量用例的流式路径也走一遍真实 HTTP + 真实 PG：runner → LiveClient → uvicorn(FakeModel)。"""
    token, user_id = auth
    model = FakeModel(FAST, FAST)
    with running_agent(model, tmp_path) as running:
        class StreamingAgent:
            def run(self, case, session_):
                with httpx.Client(timeout=30) as http:
                    return LiveClient(http=http, agent_url=running.base_url, token=token).converse(case)

        case = Case.model_validate({"id": "longrun-001", "title": "流式多轮", "suite": "longrun",
                                    "source": "human", "turns": [{"user": "问一"}, {"user": "问二"}],
                                    "expect": {"max_tool_calls": 9}, "runs": 1})
        result = runner.run_case(case, StreamingAgent(), eval_db)
    assert result.passed, [run.error or [c.detail for c in run.checks] for run in result.runs]
    transcript = result.runs[0].transcript
    assert transcript is not None
    assert transcript.answer == "好的。"
    assert [(turn.user, turn.answer, turn.stop) for turn in transcript.turns] == [
        ("问一", "好的。", "answered"), ("问二", "好的。", "answered")]
    assert transcript.usage.input_tokens == 200 and transcript.usage.output_tokens == 40
    assert len(transcript.events) == 6 and transcript.latency_ms > 0


# ---- LiveAgent.abort（阻塞 2）：线程安全关闭活跃连接 ----


class _MockJavaHandler(BaseHTTPRequestHandler):
    """最小 Java 内部接口：LiveAgent._wait_for_backend 只要求 200。"""

    def do_GET(self):
        body = b'{"userId": 1001}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        assert self.path == "/api/v1/agent/delegations"
        login = jwt.decode(self.headers["Authorization"].removeprefix("Bearer "), TEST_JWT_SECRET,
                           algorithms=["HS256"], issuer="kurumistock")
        delegated = make_token(int(login["sub"]), login["username"], "ADMIN" in login["roles"])
        body = json.dumps({"token": delegated, "expiresAt": int(time.time()) + 600}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


@contextmanager
def mock_java_backend():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockJavaHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@contextmanager
def live_eval_agent(eval_db, running, kurumi_url, *, live_db):
    agent = LiveAgent(admin_db_url=eval_db.admin_url, live_db=live_db, agent_url=running.base_url,
                      kurumi_url=kurumi_url, jwt_secret=TEST_JWT_SECRET, service_token=TEST_SERVICE_TOKEN)
    try:
        yield agent
    finally:
        with psycopg.connect(eval_db.admin_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(live_db)))


def _live_db_name(tag):
    return f"kurumi_{tag}_{uuid4().hex[:10]}"


def _single_turn_case():
    return Case.model_validate({"id": "longrun-001", "title": "abort", "suite": "longrun", "source": "human",
                                "turns": [{"user": "问"}], "expect": {"max_tool_calls": 9}, "runs": 1})


def test_live_agent_abort_closes_active_client_and_allows_reopen(eval_db, session, tmp_path):
    model = FakeModel(FAST, default=FAST)
    with running_agent(model, tmp_path) as running, mock_java_backend() as java_url, \
            live_eval_agent(eval_db, running, java_url, live_db=_live_db_name("abort")) as agent:
        client = agent.open(session)
        assert not client.http.is_closed
        agent.abort()
        agent.abort()  # 幂等
        assert client.http.is_closed
        # abort 之后可以重新 open 并正常对话
        with agent.open(session) as revived:
            transcript = revived.converse_messages(["你好"])
    assert transcript.answer == "好的。"


def test_live_agent_abort_interrupts_running_conversation(eval_db, session, tmp_path):
    slow = ScriptItem(("慢回答", "还没结束"), delay_s=0.2)
    model = FakeModel(slow, default=FAST)
    case = _single_turn_case()
    live_db = _live_db_name("abortrun")
    errors: list[BaseException] = []
    with running_agent(model, tmp_path) as running, mock_java_backend() as java_url, \
            live_eval_agent(eval_db, running, java_url, live_db=live_db) as agent:
        def conversationalist():
            try:
                agent.run(case, session)
            except BaseException as exc:  # noqa: BLE001 — 中止是预期结果
                errors.append(exc)

        thread = threading.Thread(target=conversationalist, daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while running.model.active == 0 and time.monotonic() < deadline:
            assert thread.is_alive()
            time.sleep(0.01)
        assert running.model.active >= 1, "模型调用没有开始，无法验证 abort"
        agent.abort()
        thread.join(timeout=5)
        assert not thread.is_alive(), "abort 后运行线程没有退出"
        assert errors and isinstance(errors[0], RunFailed), errors
        # abort 之后还能重新开始，旧连接不会污染下一次运行
        transcript = agent.run(case, session)
    assert transcript.answer == "好的。"


# ---- 运行中重启（ADR 0029 F3）：/v1/tasks + 真实 PG + 重启 Agent + 按游标重连 ----


class RestartModel:
    """第 1 次调用返回一个工具调用；hang_on 指定的那次调用挂住（等着被重启杀掉）；其余调用直接给最终回答。"""

    name = "fake-model"

    def __init__(self, hang_on: int | None = None, *, tool_first: bool = True):
        from tests.conftest import reply

        self._reply = reply
        self.hang_on = hang_on
        self.tool_first = tool_first
        self.calls = 0
        self.entered = threading.Event()  # 挂住的那次调用已经发起（用量已经预留）

    async def stream(self, messages, tools, max_tokens):
        self.calls += 1
        if self.calls == 1 and self.tool_first:
            yield self._reply("", ("get_positions", {}), input_tokens=100, output_tokens=20)
            return
        if self.calls == self.hang_on:
            self.entered.set()
            await asyncio.Event().wait()
        answer = self._reply("持仓为空，没有需要关注的风险。", input_tokens=100, output_tokens=20)
        yield TextDelta(answer.text)
        yield answer


class RestartableAgent:
    """同一个库上的 Agent：stop() 之后用新的模型再 start()，端口不变（客户端用原来的地址重连）。

    stop 走 uvicorn 的优雅退出：带任务授权的运行中任务只停 worker、状态留在 running，模型调用停在 open——
    和进程被杀之后留下的库状态一致（真实 SIGKILL 由 e2e 门禁的 evals/agent_proc.py 覆盖）。"""

    def __init__(self, db_url: str, state_dir: Path, java):
        self.db_url, self.state_dir, self.java = db_url, state_dir, java
        self.port = 0
        self.server = None
        self.thread = None
        self.generation = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self, model) -> None:
        from tests.conftest import TEST_PUBLIC_KEY

        self.generation += 1
        settings = Settings(AGENT_SERVICE_TOKEN=TEST_SERVICE_TOKEN, AGENT_DELEGATION_PUBLIC_KEY=TEST_PUBLIC_KEY,
                            KURUMI_API_URL="http://kurumi.test", AGENT_STATE_DIR=str(self.state_dir / "state"),
                            AGENT_DB_URL=self.db_url, AGENT_TASKS_ENABLED=True)
        app = create_app(settings=settings, model=model, transport=httpx.MockTransport(self.java))
        self.app = app
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning",
                                                    lifespan="on", access_log=False))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            if not self.thread.is_alive():
                raise RuntimeError("Agent 测试服务启动失败")
            if time.monotonic() > deadline:
                raise TimeoutError("Agent 测试服务启动超时")
            time.sleep(0.01)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
            self.thread.join(timeout=20)
            assert not self.thread.is_alive(), "Agent 没有在 20 秒内退出"
            self.server = None


class TaskRestartDriver:
    """进程内的重启故障驱动：用 LiveClient.converse_task 走 /v1/tasks，restart 钩子里停掉当前 Agent、换新模型再起。"""

    evidence_capabilities = frozenset({"cursor_resume", "final_unique", "grant_revoked", "usage_not_double_counted"})

    def __init__(self, agent: RestartableAgent, token: str, models: list):
        self.agent, self.token, self.models = agent, token, models
        self._evidence: dict = {}

    def _restart(self) -> None:
        # 挂住的模型调用已经发起之后才重启：用量预留已经落库，等价于「调用进行中进程被杀」
        assert self.models[0].entered.wait(10), "第二次模型调用没有发起"
        self.agent.stop()
        self.agent.start(self.models[1])

    def run(self, scenario_, session_=None):
        self.agent.start(self.models[0])
        try:
            with httpx.Client(timeout=30.0) as http:
                client = LiveClient(http=http, agent_url=self.agent.base_url, token=self.token)
                transcript = client.converse_task(scenario_.message, restart=self._restart,
                                                  restart_after_tool_calls=scenario_.after_tool_calls)
                self._evidence = faults.restart_evidence(client.task_evidence, transcript,
                                                         self._grant_revoked(client.task_evidence["task_id"]))
            return transcript
        finally:
            self.agent.stop()

    def evidence(self, scenario_, transcript):
        return dict(self._evidence)

    def _grant_revoked(self, task_id: str) -> bool:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            grants = [g for g in self.agent.java.grants.values() if g["task_id"] == task_id]
            if grants and all(g["revoked"] for g in grants):
                return True
            time.sleep(0.1)
        return False


@pytest.fixture
def runtime_db(eval_db):
    from app.journal_migrate import migrate

    with eval_db.scratch_db() as url:
        migrate(url)
        yield url


def _restart_rig(runtime_db, auth, tmp_path, models):
    from tests.conftest import GrantJava

    java = GrantJava(_java)
    return RestartableAgent(runtime_db, tmp_path, java), TaskRestartDriver(None, auth[0], models)


def test_restart_scenario_recovers_the_task_and_asserts_the_recovery_semantics(runtime_db, auth, tmp_path):
    models = [RestartModel(hang_on=2), RestartModel(tool_first=False)]
    agent, driver = _restart_rig(runtime_db, auth, tmp_path, models)
    driver.agent = agent
    scenario_ = next(s for s in builtin_scenarios() if s.id == "fault-restart-001")
    # 场景的断言本身：不是跳过，真的在断言恢复语义
    assert scenario_.expect.recoveries == 1 and scenario_.expect.task_status == "completed"
    assert {"cursor_resume", "final_unique", "grant_revoked", "usage_not_double_counted"} \
        <= faults.required_evidence(scenario_)

    result = run_fault_suite([scenario_], driver, Session(runtime_db, "eval_alice"))[0]

    assert result.passed, result.error
    transcript, evidence = result.transcript, result.evidence
    assert transcript.task_status == "completed" and transcript.recoveries == 1
    kinds = [event.kind for event in transcript.events]
    # 重启前的事件、恢复事件、作废半截回答之后的后续事件，终态只有一个且在最后
    assert "tool_result" in kinds and kinds.index("recovered") > kinds.index("tool_result")
    assert kinds[-1] == "done" and kinds.count("done") == 1
    seqs = [event.seq for event in transcript.events]
    assert seqs == sorted(set(seqs)) and all(seq is not None for seq in seqs)
    assert evidence["cursor_resume"] is True and evidence["final_unique"] is True
    assert evidence["grant_revoked"] is True and evidence["recovered_events"] == 1
    # 用量：重启前已结算的 120 + 作废的未结算调用按预留上限计入一次（任务输出预算 4096 - 已用 20 = 4076）
    # + 重新调用 120；
    # 额度与报告的用量一致，没有重复
    assert evidence["reported_tokens"] == 120 + 4076 + 120
    assert evidence["quota_delta_tokens"] == 120 + 4076 + 120
    assert evidence["usage_not_double_counted"] is True
    with psycopg.connect(runtime_db) as conn:
        assert conn.execute("select tokens, reserved_tokens from agent_runtime.usage_daily where user_id=%s",
                            (auth[1],)).fetchone() == (120 + 4076 + 120, 0)
    # 模型：第一个进程调用了 2 次（第 2 次挂住），重启后的进程只重新调用了 1 次
    assert models[0].calls == 2 and models[1].calls == 1


def test_restart_expectations_fail_when_the_evidence_says_otherwise():
    scenario_ = next(s for s in builtin_scenarios() if s.id == "fault-restart-001")
    transcript = done_transcript(recoveries=1, events=[
        StreamEvent(kind="meta", seq=2), StreamEvent(kind="done", seq=3, terminal=True)])
    transcript.task_status = "completed"
    good = {"cursor_resume": True, "final_unique": True, "grant_revoked": True, "usage_not_double_counted": True}
    assert check_expectations(scenario_, transcript, good) == []
    for name in good:
        problems = check_expectations(scenario_, transcript, {**good, name: False})
        assert len(problems) == 1 and name in problems[0]
    assert check_expectations(scenario_, transcript, {k: v for k, v in good.items() if k != "grant_revoked"}) \
        == ["驱动声明支持 grant_revoked，但没有提供证据"]
    # 驱动没有声明这些证据能力：显式跳过，不是静默通过
    assert faults.unsupported_expectations(scenario_, frozenset()) == sorted(good)


def test_longrun_case_with_restart_runs_through_the_task_transport(runtime_db, auth, tmp_path, eval_db):
    """case.restart 走 converse：重启后任务恢复，用例断言（恢复一次、事件一致、额度对账）通过。"""
    from evals.checks import run_checks

    models = [RestartModel(hang_on=2), RestartModel(tool_first=False)]
    agent, driver = _restart_rig(runtime_db, auth, tmp_path, models)
    case = Case.model_validate({
        "id": "longrun-restart-001", "title": "重启", "suite": "longrun", "source": "human", "runs": 1,
        "turns": [{"user": "请帮我看一下全部持仓。"}], "transport": "tasks", "restart": {"after_tool_calls": 1},
        "expect": {"tools_called": ["get_positions"], "stop": "answered", "task_status": "completed",
                   "recoveries": 1, "events_consistent": True, "quota_overcount_max_tokens": 0}})
    driver.agent = agent
    agent.start(models[0])
    try:
        with httpx.Client(timeout=30.0) as http:
            client = LiveClient(http=http, agent_url=agent.base_url, token=auth[0])
            transcript = client.converse(case, restart=driver._restart)
    finally:
        agent.stop()
    checks = run_checks(case, transcript)
    assert all(c.passed for c in checks), [(c.name, c.detail) for c in checks if not c.passed]
    assert transcript.quota_delta_tokens == transcript.usage.total_tokens == 120 + 4076 + 120


def test_task_transport_without_restart_matches_quota_to_usage(runtime_db, auth, tmp_path):
    from evals.checks import run_checks

    model = RestartModel()
    agent, _ = _restart_rig(runtime_db, auth, tmp_path, [model])
    case = Case.model_validate({
        "id": "longrun-tasks-001", "title": "任务接口", "suite": "longrun", "source": "human", "runs": 1,
        "turns": [{"user": "请帮我看一下全部持仓。"}], "transport": "tasks",
        "expect": {"stop": "answered", "task_status": "completed", "recoveries": 0, "events_consistent": True,
                   "quota_overcount_max_tokens": 0, "max_total_tokens": 240}})
    agent.start(model)
    try:
        with httpx.Client(timeout=30.0) as http:
            client = LiveClient(http=http, agent_url=agent.base_url, token=auth[0])
            # 环境提供了重启控制，但这条用例没有 restart：不能被拿去重启（以前的实现会）
            transcript = client.converse(case, restart=lambda: pytest.fail("没有 restart 的用例不应该重启 Agent"))
    finally:
        agent.stop()
    assert all(c.passed for c in run_checks(case, transcript))
    assert client.task_evidence["final_events"] == 1 and client.task_evidence["cursor_resume"] is None
    assert transcript.usage.total_tokens == 240


def test_restart_case_without_a_restart_control_fails_loudly(runtime_db, auth, tmp_path):
    model = RestartModel()
    agent, _ = _restart_rig(runtime_db, auth, tmp_path, [model])
    case = Case.model_validate({
        "id": "longrun-restart-002", "title": "重启", "suite": "longrun", "source": "human", "runs": 1,
        "turns": [{"user": "问"}], "transport": "tasks", "restart": {"after_tool_calls": 1},
        "expect": {"recoveries": 1}})
    agent.start(model)
    try:
        with httpx.Client(timeout=30.0) as http, pytest.raises(RunFailed, match="重启控制"):
            LiveClient(http=http, agent_url=agent.base_url, token=auth[0]).converse(case)
    finally:
        agent.stop()
