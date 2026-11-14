import json

import pytest
from pydantic import ValidationError

from app.config import MemorySettings, RagSettings, Settings
from app.providers import providers_from_env
from app.release import baseline_mismatch, manifest


def environment(profile="production", **extra):
    return {"AGENT_RELEASE_PROFILE": profile, "DEEPSEEK_API_KEY": "private-ds-key",
            "OPENCODE_API_KEY": "private-go-key", **extra}


def test_service_and_eval_share_features(monkeypatch):
    monkeypatch.setenv("AGENT_RELEASE_PROFILE", "production")
    monkeypatch.setenv("RETRIEVAL_URL", "http://localhost:8100")
    assert RagSettings().rag_enabled and MemorySettings().memory_enabled
    assert [p.name for p in providers_from_env("test", env=environment())] == ["deepseek"]
    assert [p.name for p in providers_from_env("test", env=environment("candidate-go"))] == [
        "opencode-go", "deepseek"]
    monkeypatch.setenv("MEMORY_ENABLED", "false")
    assert not MemorySettings().memory_enabled
    monkeypatch.setenv("RAG_TOP_K", "6")
    with pytest.raises(ValidationError, match="冲突"):
        RagSettings()


def test_candidate_requires_its_fallback_credentials():
    with pytest.raises(ValueError, match="deepseek"):
        providers_from_env("test", env=environment("candidate-go", DEEPSEEK_API_KEY=""))


def test_release_metadata_contains_no_credentials():
    record = manifest(environment())
    encoded = json.dumps(record)
    assert "private-ds-key" not in encoded and "private-go-key" not in encoded
    assert record["providers"] == ["deepseek"]
    assert len(record["fingerprint"]) == 64 and record["revision"]


def test_baseline_rejects_different_profiles_and_legacy_reports():
    current = {"release": manifest(environment())}
    assert baseline_mismatch(current, current) is None
    assert baseline_mismatch(current, {"release": manifest(environment("candidate-go"))})
    assert baseline_mismatch(current, {})
    assert baseline_mismatch({}, {})


def test_smoke_cannot_mix_single_and_dual_provider_baselines():
    primary = manifest(environment("smoke"))
    fallback = manifest(environment("smoke", OPENCODE_API_KEY=""))
    assert primary["fingerprint"] != fallback["fingerprint"]


def test_emergency_shutdown_cannot_reuse_release_baseline():
    regular = manifest(environment())
    degraded = manifest(environment(MEMORY_ENABLED="false"))
    assert degraded["settings"]["MEMORY_ENABLED"] == "false"
    assert regular["fingerprint"] != degraded["fingerprint"]


def test_invalid_profile_does_not_echo_secret_inputs():
    with pytest.raises(ValidationError) as caught:
        Settings(AGENT_RELEASE_PROFILE="production", AGENT_SERVICE_TOKEN="sensitive-service-token-1234567890",
                 DEEPSEEK_API_KEY="sensitive-model-key", RAG_TOP_K=6)
    assert "sensitive-service-token" not in str(caught.value)
    assert "sensitive-model-key" not in str(caught.value)


def test_write_proof_is_named_and_fingerprints_the_actual_write_prompt():
    from app.release import profile_environment
    env = profile_environment(environment("write-proof"))
    assert env["AGENT_WRITE_TOOLS_ENABLED"] == env["AGENT_WRITES_ENABLED"] == "true"
    assert env["MEMORY_ENABLED"] == "true"
    assert env["RAG_ENABLED"] == env["AGENT_TASKS_ENABLED"] == "false"
    record = manifest(environment("write-proof"))
    assert "system_write" in record["prompts"]
    assert record["fingerprint"] != manifest(environment("smoke"))["fingerprint"]


@pytest.mark.parametrize(("profile", "capabilities", "accepted"), [
    ("production", {"memory"}, False),
    ("candidate-go", {"memory", "write"}, False),
    ("write-proof", {"memory"}, False),
    ("write-proof", {"write"}, False),
    ("write-proof", {"memory", "write"}, True),
    ("production", {"rag", "memory"}, True),
])
def test_cli_requires_its_named_profile_capabilities(monkeypatch, profile, capabilities, accepted):
    from types import SimpleNamespace

    from evals import __main__ as cli

    class ReachedJudge(Exception):
        pass

    def at_judge():
        raise ReachedJudge

    monkeypatch.setattr(cli, "manifest", lambda: {"profile": profile})
    monkeypatch.setattr(cli.dataset, "load", lambda: SimpleNamespace())
    monkeypatch.setattr(cli.dataset, "lint", lambda ds: [])
    monkeypatch.setattr(cli, "load_agent", lambda _: SimpleNamespace(capabilities=capabilities))
    monkeypatch.setattr(cli.judge, "from_env", at_judge)
    args = SimpleNamespace(baseline=None, suite=None, agent="controlled:agent", judge=True)
    if accepted:
        with pytest.raises(ReachedJudge):
            cli.run(args)
    else:
        assert cli.run(args) == 1
