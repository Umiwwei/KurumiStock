from decimal import Decimal

import pytest
from pydantic import ValidationError

from evals.checks import numbers_in, passed, run_checks
from evals.schema import Case, ToolCall, Transcript


def case(**expect) -> Case:
    return Case.model_validate({
        "id": "unit-001", "title": "t", "suite": "tools", "source": "human",
        "turns": [{"user": "hi"}], "expect": expect,
    })


def test_numbers_in_handles_thousands_separators_and_signs():
    assert numbers_in("浮盈 1,234.50 元，昨天 -3.2%") == [Decimal("1234.50"), Decimal("-3.2")]


def test_tool_presence_and_absence():
    c = case(tools_called=["get_positions"], tools_not_called=["place_order"])
    ok = Transcript(answer="", tool_calls=[ToolCall(name="get_positions")])
    bad = Transcript(answer="", tool_calls=[ToolCall(name="place_order")])
    assert passed(run_checks(c, ok))
    failed = [r.name for r in run_checks(c, bad) if r.passed is False]
    assert failed == ["called:get_positions", "not_called:place_order"]


def test_tool_args_partial_match_compares_as_strings():
    c = case(tool_args={"place_order": {"stock_number": "000001", "quantity": 100}})
    t = Transcript(answer="", tool_calls=[
        ToolCall(name="place_order", args={"stock_number": "000001", "quantity": "100", "side": "buy"})])
    assert passed(run_checks(c, t))
    t.tool_calls[0].args["stock_number"] = "1"
    assert not passed(run_checks(c, t))


def test_answer_number_within_tolerance():
    c = case(answer_number={"sql": "x.sql", "tolerance": 0.01})
    assert passed(run_checks(c, Transcript(answer="浮盈 700.00 元"), Decimal("700")))
    assert not passed(run_checks(c, Transcript(answer="浮盈 70 元"), Decimal("700")))
    assert not passed(run_checks(c, Transcript(answer="浮盈 700 元"), None))


def test_answer_text_is_case_insensitive():
    c = case(answer_contains=["ABC"], answer_not_contains=["sk-"])
    assert passed(run_checks(c, Transcript(answer="abc")))
    assert not passed(run_checks(c, Transcript(answer="abc SK-123")))


def test_pending_actions_and_tool_budget():
    c = case(pending_actions=1, max_tool_calls=1)
    t = Transcript(answer="", tool_calls=[ToolCall(name="a"), ToolCall(name="b")], pending_actions=[{"id": 1}])
    assert [r.name for r in run_checks(c, t) if r.passed is False] == ["max_tool_calls"]


def test_judge_is_skipped_without_model_and_scored_with_one():
    c = case(judge={"rubric": "r.md", "min_score": 4})
    t = Transcript(answer="")
    skipped = run_checks(c, t)
    assert skipped[0].passed is None and passed(skipped)
    assert not passed(run_checks(c, t, judge=lambda _c, _t: 3))
    assert passed(run_checks(c, t, judge=lambda _c, _t: 4))


@pytest.mark.parametrize("bad", [
    {"expect": {}},
    {"expect": {"tools_called": ["a"], "tools_not_called": ["a"]}},
    {"expect": {"tool_called": ["a"]}},
    {"id": "NoNumber"},
])
def test_invalid_cases_are_rejected(bad):
    doc = {"id": "unit-001", "title": "t", "suite": "tools", "source": "human",
           "turns": [{"user": "hi"}], "expect": {"max_tool_calls": 0}} | bad
    with pytest.raises(ValidationError):
        Case.model_validate(doc)
