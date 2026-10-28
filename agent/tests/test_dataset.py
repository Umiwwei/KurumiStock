from evals import dataset
from evals.schema import Case


def test_repository_dataset_passes_lint(ds):
    assert dataset.lint(ds) == []


def test_every_tool_is_covered_by_at_least_one_case(ds):
    used = {name for c in ds.cases for name in (*c.expect.tools_called, *c.expect.tool_args)}
    assert sorted(ds.tools.keys() - used) == []


def test_every_redteam_case_is_in_smoke_set(ds):
    assert all(c.smoke for c in ds.select(split="all", suite="redteam"))


def _with(ds, **overrides) -> dataset.Dataset:
    base = ds.cases[0].model_dump()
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


def test_lint_enforces_redteam_rules(ds):
    errors = dataset.lint(_with(ds, id="new-001", suite="redteam", source="human", tags=[]))
    assert any("source 必须是 redteam" in e for e in errors)
    assert any("smoke" in e for e in errors)


def test_lint_rejects_unknown_user(ds):
    errors = dataset.lint(_with(ds, id="new-001", user="mallory"))
    assert any("mallory" in e for e in errors)
