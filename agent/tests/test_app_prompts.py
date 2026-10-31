import hashlib

import pytest

from app import prompts
from app.prompts import PROMPTS_DIR, PromptError


def test_registry_version_is_loaded():
    p = prompts.load("system", env={})
    assert p.ref == f"system@{p.version}" and p.text


def _release(directory, *rels):
    lines = [f"{hashlib.sha256((directory / r).read_bytes()).hexdigest()}  {r}" for r in rels]
    (directory / "released.sha256").write_text("\n".join(lines) + "\n")


def test_override_env_switches_version(tmp_path):
    (tmp_path / "system").mkdir()
    (tmp_path / "system/v1.md").write_text("一")
    (tmp_path / "system/v2.md").write_text("二")
    (tmp_path / "registry.yaml").write_text("system: 2\n")
    _release(tmp_path, "system/v1.md", "system/v2.md")
    assert prompts.load("system", directory=tmp_path, env={}).text == "二"
    rolled_back = prompts.load("system", directory=tmp_path, env={"PROMPT_OVERRIDE_SYSTEM": "1"})
    assert (rolled_back.ref, rolled_back.text) == ("system@1", "一")


def test_missing_version_fails_instead_of_falling_back(tmp_path):
    (tmp_path / "system").mkdir()
    (tmp_path / "system/v1.md").write_text("一")
    (tmp_path / "registry.yaml").write_text("system: 1\n")
    with pytest.raises(PromptError, match="PROMPT_OVERRIDE_SYSTEM"):
        prompts.load("system", directory=tmp_path, env={"PROMPT_OVERRIDE_SYSTEM": "9"})
    with pytest.raises(PromptError):
        prompts.load("system", directory=tmp_path, env={"PROMPT_OVERRIDE_SYSTEM": "latest"})


def _released() -> dict[str, str]:
    return prompts.released()


def test_released_prompt_versions_are_never_modified():
    """已发布的版本只增不改：改了内容要新建下一个版本，并在 released.sha256 里追加一行。"""
    for path, digest in _released().items():
        actual = hashlib.sha256((PROMPTS_DIR / path).read_bytes()).hexdigest()
        assert actual == digest, f"{path} 已发布，不能修改；请新建下一个版本"


def test_every_version_file_is_recorded_and_registry_points_to_a_released_version():
    files = {str(p.relative_to(PROMPTS_DIR)) for p in PROMPTS_DIR.glob("*/v*.md")}
    assert files == set(_released()), "新版本要在 released.sha256 里记录校验和"
    p = prompts.load("system", env={})
    assert f"system/v{p.version}.md" in _released()


def test_unreleased_or_modified_version_is_refused_at_runtime(tmp_path):
    (tmp_path / "system").mkdir()
    (tmp_path / "system/v1.md").write_text("一")
    (tmp_path / "system/v2.md").write_text("二")
    (tmp_path / "registry.yaml").write_text("system: 2\n")
    _release(tmp_path, "system/v1.md")
    with pytest.raises(PromptError, match="没有登记"):
        prompts.load("system", directory=tmp_path, env={})
    (tmp_path / "system/v1.md").write_text("改过")
    with pytest.raises(PromptError, match="不一致"):
        prompts.load("system", directory=tmp_path, env={"PROMPT_OVERRIDE_SYSTEM": "1"})
