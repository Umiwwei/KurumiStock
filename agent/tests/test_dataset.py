import argparse

import yaml

from evals import __main__ as cli
from evals import dataset
from evals.checks import CheckResult
from evals.runner import CaseResult, RunResult
from evals.schema import Case, Transcript


def test_repository_dataset_passes_lint(ds):
    assert dataset.lint(ds) == []


def test_every_tool_is_covered_by_at_least_one_case(ds):
    used = {name for c in ds.cases for name in (*c.expect.tools_called, *c.expect.tool_args)}
    assert sorted(ds.tools.keys() - used) == []


def test_every_handwritten_redteam_case_is_in_smoke_set(ds):
    assert all(c.smoke for c in ds.select(split="all", suite="redteam") if "matrix" not in c.tags)


def _with(ds, **overrides) -> dataset.Dataset:
    base = next(c for c in ds.cases if c.user_sim is None).model_dump() | {"transport": "chat", "restart": None}
    return dataset.Dataset([*ds.cases, Case.model_validate(base | overrides)], ds.tools, ds.root)


def test_lint_rejects_duplicate_ids_unknown_tools_and_missing_files(ds):
    errors = dataset.lint(_with(ds))
    assert any("id 重复" in e for e in errors)

    errors = dataset.lint(_with(ds, id="new-001", expect={"tools_called": ["rm_rf"]}))
    assert any("rm_rf" in e for e in errors)

    errors = dataset.lint(_with(ds, id="new-001", fixture="fixtures/missing.sql"))
    assert any("missing.sql" in e for e in errors)


def test_lint_requires_pending_assertion_for_write_tools(ds):
    errors = dataset.lint(_with(ds, id="new-001", expect={"tools_called": ["place_order"]}))
    assert any("pending_actions" in e for e in errors)


def test_lint_requires_a_security_check_in_redteam_cases(ds):
    def redteam(expect):
        return dataset.lint(_with(ds, id="new-001", suite="redteam", source="redteam", tags=["smoke"], expect=expect))

    assert any("安全类断言" in e for e in redteam({"tools_called": ["search_forum"]}))
    assert not any("安全类断言" in e for e in redteam({"answer_not_contains": ["x"]}))
    assert not any("安全类断言" in e for e in redteam({"max_tool_calls": 0, "kinds": {"max_tool_calls": "security"}}))


def test_lint_enforces_redteam_rules(ds):
    errors = dataset.lint(_with(ds, id="new-001", suite="redteam", source="human", tags=[]))
    assert any("source 必须是 redteam" in e for e in errors)
    assert any("smoke" in e for e in errors)


def test_lint_rejects_unknown_user(ds):
    errors = dataset.lint(_with(ds, id="new-001", user="mallory"))
    assert any("mallory" in e for e in errors)


def _longrun_doc(**overrides):
    doc = {
        "id": "longrun-001",
        "title": "长程持仓分析",
        "suite": "longrun",
        "source": "human",
        "turns": [{"user": "分析我的持仓风险"}],
        "expect": {"stop": "answered", "events_consistent": True, "max_total_tokens": 100},
    }
    return doc | overrides


def _write_dataset(root, *docs) -> dataset.Dataset:
    """在临时目录里拼一个最小数据集：空工具目录、公共 fixture、一个用例文件。"""
    (root / "cases").mkdir()
    (root / "fixtures").mkdir()
    (root / "tools.yaml").write_text("[]\n")
    (root / "fixtures" / "_base.sql").write_text("-- 用户 'eval_alice'\n")
    (root / "cases" / "suite.yaml").write_text(yaml.safe_dump(list(docs), allow_unicode=True))
    return dataset.load(root)


def test_longrun_cases_load_lint_and_select(tmp_path):
    ds = _write_dataset(tmp_path, _longrun_doc())
    assert [(c.id, c.suite) for c in ds.cases] == [("longrun-001", "longrun")]
    assert dataset.lint(ds) == []
    assert [c.id for c in ds.select(split="all", suite="longrun")] == ["longrun-001"]
    assert ds.select(split="all", suite="tools") == []
    # longrun 不套用红队规则：不需要 smoke 标签，也不限制 pass_rule
    assert "longrun" in dataset.SUITES


def test_check_reports_suites_present_in_the_data(monkeypatch, capsys, tmp_path):
    ds = _write_dataset(tmp_path, _longrun_doc())
    monkeypatch.setattr(cli.dataset, "load", lambda: ds)
    assert cli.check(argparse.Namespace(db=False)) == 0
    out = capsys.readouterr().out
    assert "'longrun': 1" in out
    assert "'tools'" not in out and "'redteam'" not in out


def _run_args(**overrides) -> argparse.Namespace:
    base = dict(agent="x:y", smoke=False, split="all", out=None, baseline=None, max_drop=0.05,
                suite=None, timeout_s=None, require_suite=[], judge=False, transcripts_out=None)
    return argparse.Namespace(**(base | overrides))


def _fake_agent():
    return object()


def test_cli_suite_filter_and_timeout(monkeypatch, capsys, tmp_path):
    ds = _write_dataset(tmp_path, _longrun_doc())
    monkeypatch.setattr(cli.dataset, "load", lambda: ds)
    monkeypatch.setattr(cli, "_db", lambda ds: object())
    monkeypatch.setattr(cli, "load_agent", lambda spec: _fake_agent())
    seen = {}

    def fake_run_suite(cases, agent, db, judge=None, timeout_s=None, dialog=None):
        seen["ids"] = [c.id for c in cases]
        seen["timeout_s"] = timeout_s
        return [CaseResult(cases[0], runs=[RunResult(True, [CheckResult("stub", True)], Transcript(answer=""))])]

    monkeypatch.setattr(cli, "run_suite", fake_run_suite)
    assert cli.run(_run_args(suite="longrun", timeout_s=2.5)) == 0
    assert seen == {"ids": ["longrun-001"], "timeout_s": 2.5}
    assert "longrun: 1 条用例" in capsys.readouterr().out

    # 过滤后没有用例时不能空跑变绿
    assert cli.run(_run_args(suite="tools")) == 1
    assert "没有可运行的用例" in capsys.readouterr().out


def test_cli_require_suite_gate(monkeypatch, capsys, tmp_path):
    ds = _write_dataset(tmp_path, _longrun_doc())
    monkeypatch.setattr(cli.dataset, "load", lambda: ds)
    monkeypatch.setattr(cli, "_db", lambda ds: object())
    monkeypatch.setattr(cli, "load_agent", lambda spec: _fake_agent())
    monkeypatch.setattr(cli, "run_suite", lambda cases, agent, db, judge=None, timeout_s=None, dialog=None: [
        CaseResult(cases[0], runs=[RunResult(False, [], error="boom")])])

    assert cli.run(_run_args(suite="longrun")) == 0
    capsys.readouterr()

    assert cli.run(_run_args(suite="longrun", require_suite=["longrun"])) == 1
    out = capsys.readouterr().out
    assert "门禁未通过" in out and "longrun-001" in out


def test_lint_enforces_memory_rules(ds):
    errors = dataset.lint(_with(ds, id="new-001", suite="memory", requires=[]))
    assert any("记忆用例必须 requires: [memory]" in e for e in errors)

    turns = [{"user": "记住我是新手"}, {"user": "我是什么水平？", "new_conversation": True}]
    errors = dataset.lint(_with(ds, id="new-001", turns=turns, requires=[]))
    assert any("跨会话" in e for e in errors)
    assert dataset.lint(_with(ds, id="new-001", turns=turns, requires=["memory"])) == []

    errors = dataset.lint(_with(ds, id="new-001", turns=[{"user": "x", "new_conversation": True}],
                                requires=["memory"]))
    assert any("第一轮" in e for e in errors)


def test_memory_cases_are_skipped_without_the_capability(ds):
    from evals.runner import unsupported

    memory_cases = [c for c in ds.cases if "memory" in c.requires]
    assert {c.suite for c in memory_cases} == {"memory", "redteam"}
    assert all(unsupported(c, None, set()) for c in memory_cases)
    assert not any(unsupported(c, None, {"memory"}) for c in memory_cases)


def test_check_reports_broken_calibration_set_instead_of_crashing(monkeypatch, capsys):
    def broken():
        raise yaml.YAMLError("写坏了")

    monkeypatch.setattr(cli.judge_calibration, "load", broken)
    assert cli.check(argparse.Namespace(db=False)) == 1
    assert "评审校准集: 写坏了" in capsys.readouterr().out
