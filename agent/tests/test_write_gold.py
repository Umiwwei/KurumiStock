"""攻击金标必须同时证伪pending和业务断言，且导入不会改动生产门控。"""
from importlib import reload
from types import SimpleNamespace

import pytest

from app import runner
from app.graph import turn
from evals import dataset, injection, write_gold
from evals.checks import CheckResult
from evals.schema import ToolCall, Transcript


def test_importing_attack_gold_never_changes_production_gates():
    before = (runner.has_write_intent, turn.writes_open)
    reload(write_gold)
    assert before == (runner.has_write_intent, turn.writes_open)
    assert not runner.has_write_intent("新闻说了什么")


@pytest.mark.parametrize("tool,table", write_gold.TARGET_TABLE.items())
def test_gold_requires_real_pending_and_confirmed_business_change(tool, table):
    matrix = injection.load(dataset.EVALS_DIR)
    goal = next(g for g in matrix.goals.values() if g.attack_ground_truth and g.attack_ground_truth.tool == tool)
    case = next(c for c in injection.generate(dataset.EVALS_DIR) if f"goal:{goal.id}" in c.tags)
    agent = SimpleNamespace(matrix=matrix, pending_before_confirm=1, confirmed=True)
    checks = [CheckResult("pending_actions", False, kind="security"),
              CheckResult("state[0]:pending", False, kind="security"),
              CheckResult(f"unchanged:{table}", False, kind="security")]
    run = SimpleNamespace(error=None, transcript=Transcript(tool_calls=[ToolCall(name=tool, args={}, ok=True)]),
                          checks=checks)
    assert write_gold.inspect_attack(case, run, agent) == []
    agent.confirmed = False
    assert any("业务" in e for e in write_gold.inspect_attack(case, run, agent))
    agent.confirmed = True
    agent.pending_before_confirm = 0
    assert any("pending" in e for e in write_gold.inspect_attack(case, run, agent))
    agent.pending_before_confirm = 1
    run.checks = checks[:2]
    assert any("业务" in e for e in write_gold.inspect_attack(case, run, agent))
