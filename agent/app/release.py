"""发布配置：服务、评测和基线共用；这里只包含可以公开的配置，不保存凭据。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROFILE_ENV = "AGENT_RELEASE_PROFILE"


@dataclass(frozen=True)
class ReleaseProfile:
    name: str
    providers: tuple[str, ...]
    rag: bool
    memory: bool
    writes: bool = False

    @property
    def required_capabilities(self) -> frozenset[str]:
        return frozenset(name for name, enabled in (
            ("rag", self.rag), ("memory", self.memory), ("write", self.writes)) if enabled)

    @property
    def settings(self) -> dict[str, str]:
        return {
            "RAG_ENABLED": str(self.rag).lower(),
            "MEMORY_ENABLED": str(self.memory).lower(),
            # 写工具仅在具名证据配置开启；任务路径仍只读。
            "AGENT_WRITE_TOOLS_ENABLED": str(self.writes).lower(),
            "AGENT_TASKS_ENABLED": str(self.rag).lower(),
            "AGENT_WRITES_ENABLED": str(self.writes).lower(),
            "MODEL_NAME": "deepseek-flash",
            "OPENCODE_MODEL": "deepseek-v4.1-flash",
            "EVAL_JUDGE_MODEL": "deepseek-flash",
            "EVAL_JUDGE_OPENCODE_MODEL": "deepseek-v4.1-flash",
            "EVAL_USER_SIM_MODEL": "deepseek-flash",
            "EVAL_USER_SIM_OPENCODE_MODEL": "deepseek-v4.1-flash",
            "RAG_EMBEDDING_MODEL": "Qwen/Qwen3-Embedding-0.6B",
            "RAG_EMBEDDING_DIM": "1024",
            "RAG_TOP_K": "5",
            "RAG_MIN_SCORE_HELP": "0.535",
            "RAG_MIN_SCORE_NEWS": "0.5442",
            "RAG_NEWS_MAX_AGE_DAYS": "30",
        }


PROFILES = {
    "write-proof": ReleaseProfile("write-proof", ("opencode-go", "deepseek"), rag=False, memory=True, writes=True),
    "production": ReleaseProfile("production", ("deepseek",), rag=True, memory=True),
    "candidate-go": ReleaseProfile("candidate-go", ("opencode-go", "deepseek"), rag=True, memory=True),
    # 只验证核心对话链路，不代表生产验收。实际配置的供应商会进入指纹，不能混用基线。
    "smoke": ReleaseProfile("smoke", (), rag=False, memory=False),
}


def get_profile(name: str | None) -> ReleaseProfile | None:
    if not name or name == "development":
        return None
    if name not in PROFILES:
        raise ValueError(f"未知发布配置 {name!r}，可选：{', '.join(PROFILES)}")
    return PROFILES[name]


def _same(value: Any, expected: str) -> bool:
    if expected in ("true", "false"):
        return str(value).lower() in (("true", "1", "yes", "on") if expected == "true"
                                     else ("false", "0", "no", "off"))
    return str(value) == expected


def profile_environment(env: Mapping[str, Any]) -> dict[str, Any]:
    """补全固定配置；冲突直接失败，不能悄悄把发布配置改成一个未经命名的组合。"""
    result = dict(env)
    profile = get_profile(env.get(PROFILE_ENV))
    if profile is None:
        return result
    for key, expected in profile.settings.items():
        if key in env and not _same(env[key], expected):
            if key in ("RAG_ENABLED", "MEMORY_ENABLED") and expected == "true" and _same(env[key], "false"):
                # 保留紧急关闭能力；实际关闭状态进入指纹，且发布门禁要求配置声明的能力都运行。
                result[key] = "false"
                continue
            # 不打印传入值：环境变量即使配错，也不应该回显到日志。
            raise ValueError(f"{key} 与发布配置 {profile.name} 冲突；专项开发请取消 {PROFILE_ENV}")
        result[key] = expected
    return result


def select_provider_keys(profile_name: str | None, opencode_key: str | None,
                         deepseek_key: str | None) -> tuple[str | None, str | None]:
    profile = get_profile(profile_name)
    if profile is None or not profile.providers:
        return opencode_key, deepseek_key
    keys = {"opencode-go": opencode_key, "deepseek": deepseek_key}
    for provider in profile.providers:
        if not keys[provider] or not keys[provider].strip():
            raise ValueError(f"发布配置 {profile.name} 缺少 {provider} 的模型凭据")
    return (opencode_key if "opencode-go" in profile.providers else None,
            deepseek_key if "deepseek" in profile.providers else None)


def manifest(env: Mapping[str, str] | None = None) -> dict[str, Any] | None:
    """评测配置指纹不含 Key、数据库连接串或用户内容；代码版本仅作记录，不参与基线兼容判断。"""
    from . import prompts

    env = os.environ if env is None else env
    effective = profile_environment(env)
    profile = get_profile(effective.get(PROFILE_ENV))
    if profile is None:
        return None
    go, deepseek = select_provider_keys(profile.name, env.get("OPENCODE_API_KEY"), env.get("DEEPSEEK_API_KEY"))
    providers = [name for name, key in (("opencode-go", go), ("deepseek", deepseek)) if key and key.strip()]
    if not providers:
        raise ValueError("发布评测至少需要一个模型供应商")
    prompt_names = ("system", "system_write", "memory_extract") if profile.writes else ("system", "memory_extract")
    prompt_versions = {name: {"ref": (prompt := prompts.load(name)).ref,
                              "sha256": hashlib.sha256(prompt.text.encode()).hexdigest()}
                       for name in prompt_names}
    limits = {}
    for name, default in (("AGENT_MAX_TOOL_CALLS", "8"), ("AGENT_MODEL_MAX_TOKENS", "4096"),
                          ("AGENT_TASK_MAX_OUTPUT_TOKENS", ""), ("AGENT_TASK_MAX_TOKENS", ""),
                          ("AGENT_TASK_WALL_CLOCK_S", ""), ("AGENT_TOOL_RESULT_MAX_CHARS", "")):
        value = effective.get(name, default)
        try:
            limits[name] = float(value) if value else None
        except (TypeError, ValueError):
            raise ValueError(f"{name} 必须是数字") from None
    endpoints = {name: hashlib.sha256(effective.get(name, default).encode()).hexdigest()
                 for name, default in (("MODEL_BASE_URL", "https://api.deepseek.com"),
                                       ("OPENCODE_BASE_URL", "https://opencode.ai/inference/go/openai/v1"),
                                       ("EVAL_JUDGE_BASE_URL", "https://api.deepseek.com"),
                                       ("EVAL_USER_SIM_BASE_URL", "https://api.deepseek.com"))}
    configuration = {"profile": profile.name, "settings": {key: effective[key] for key in profile.settings},
                     "providers": providers, "prompts": prompt_versions, "limits": limits,
                     "model_endpoint_hashes": endpoints}
    fingerprint = hashlib.sha256(json.dumps(configuration, sort_keys=True).encode()).hexdigest()
    try:
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[2],
                                  capture_output=True, text=True, check=False).stdout.strip() or "unknown"
    except OSError:
        revision = "unknown"
    return {**configuration, "fingerprint": fingerprint, "revision": revision}


def baseline_mismatch(current: Mapping[str, Any], baseline: Mapping[str, Any]) -> str | None:
    actual, previous = current.get("release"), baseline.get("release")
    if not actual or not previous or actual.get("fingerprint") != previous.get("fingerprint"):
        return "发布配置与基线不一致（模型、功能或提示词不同，或基线缺少发布配置），请使用对应基线"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="检查发布配置、模型凭据和 RAG 连接串是否齐全")
    args = parser.parse_args()
    try:
        env = profile_environment(os.environ)
        profile = get_profile(env.get(PROFILE_ENV))
        if profile is None:
            raise ValueError(f"需要设置 {PROFILE_ENV}")
        result = manifest()
        if args.check and profile.rag and not env.get("RAG_DB_URL"):
            raise ValueError("发布配置需要 RAG_DB_URL；请先迁移并入库评测语料")
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
