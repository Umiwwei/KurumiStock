"""提示词注册表：提示词放在仓库里，版本只增不改，registry.yaml 决定线上用哪个版本。

紧急回滚用环境变量 PROMPT_OVERRIDE_<名称大写>（例如 PROMPT_OVERRIDE_SYSTEM=1）。
每次模型调用都把「名称@版本」写进追踪（app/tracing.py）和运行记录。
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

PROMPTS_DIR = Path(__file__).resolve().parent
_VERSION_FILE = re.compile(r"^v(\d+)\.md$")


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    text: str

    @property
    def ref(self) -> str:
        """写进追踪和审计日志的标识：名称@版本。"""
        return f"{self.name}@{self.version}"


class PromptError(Exception):
    pass


def available_versions(name: str, directory: Path = PROMPTS_DIR) -> list[int]:
    folder = directory / name
    if not folder.is_dir():
        return []
    return sorted(int(m.group(1)) for p in folder.iterdir() if (m := _VERSION_FILE.match(p.name)))


def released(directory: Path = PROMPTS_DIR) -> dict[str, str]:
    """released.sha256：已发布版本的相对路径 → 校验和。"""
    path = directory / "released.sha256"
    if not path.is_file():
        return {}
    lines = path.read_text(encoding="utf-8").splitlines()
    return {rel: digest for digest, rel in (line.split() for line in lines if line.strip())}


def load(name: str, *, directory: Path = PROMPTS_DIR, env: Mapping[str, str] | None = None) -> Prompt:
    """按注册表（或 PROMPT_OVERRIDE_<名称>）加载提示词。版本不存在时报错，不悄悄换成别的版本。"""
    env = os.environ if env is None else env
    registry = yaml.safe_load((directory / "registry.yaml").read_text(encoding="utf-8")) or {}
    override = env.get(f"PROMPT_OVERRIDE_{name.upper()}")
    raw = override if override else registry.get(name)
    if raw is None:
        raise PromptError(f"注册表里没有提示词 {name}")
    try:
        version = int(str(raw).removeprefix("v"))
    except ValueError:
        raise PromptError(f"提示词 {name} 的版本不是数字: {raw!r}") from None
    path = directory / name / f"v{version}.md"
    if not path.is_file():
        source = f"PROMPT_OVERRIDE_{name.upper()}" if override else "registry.yaml"
        raise PromptError(f"{source} 指定的 {name}@{version} 不存在，可用版本 {available_versions(name, directory)}")
    # 只加载已发布（登记了校验和）且内容没被改过的版本
    rel = f"{name}/v{version}.md"
    digest = released(directory).get(rel)
    if digest is None:
        raise PromptError(f"{rel} 没有登记在 released.sha256 里，不能上线")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise PromptError(f"{rel} 的内容和 released.sha256 里的校验和不一致；已发布的版本不能修改")
    return Prompt(name, version, data.decode("utf-8").strip())
