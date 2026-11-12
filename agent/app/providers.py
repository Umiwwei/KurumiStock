"""模型供应商：主用 OpenCode Go，兜底 DeepSeek 官方（docs/agent/eval-env-injection-plan.md D13）。

服务、评审和记忆抽取评测都从这里取供应商清单，只配了一个 Key 时就只有那一个供应商。
OpenCode 的 Key 只发给 OPENCODE_BASE_URL，DeepSeek 的 Key 只发给 MODEL_BASE_URL，互不跟随。
"""

from __future__ import annotations

import hashlib
import os
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from .model import OpenAICompatibleModel
from .quota import BreakerGroup, CircuitBreaker, FailoverModel, ResilientModel
from .release import PROFILE_ENV, profile_environment, select_provider_keys

OPENCODE = "opencode-go"
DEEPSEEK = "deepseek"
# 注意是 Go 订阅的地址，不是按量付费的 /inference/openai/...
OPENCODE_BASE_URL = "https://opencode.ai/inference/go/openai/v1"
OPENCODE_MODEL = "deepseek-v4.1-flash"
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-flash"


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    base_url: str
    api_key: str = field(repr=False)
    model: str
    # Go 文档要求带自己的 User-Agent 和稳定的 x-opencode-session，DeepSeek 不需要
    headers: Mapping[str, str] = field(default_factory=dict)
    send_session: bool = False


def resolve_providers(*, user_agent: str, opencode_key: str | None, deepseek_key: str | None,
                      opencode_base_url: str | None = None, opencode_model: str | None = None,
                      deepseek_base_url: str | None = None,
                      deepseek_model: str | None = None,
                      release_profile: str | None = None) -> list[ProviderConfig]:
    """按优先级返回配了 Key 的供应商。空白的 Key 算没配（compose 的 ${X:-} 传进来的就是空字符串）。"""
    opencode_key, deepseek_key = select_provider_keys(release_profile, opencode_key, deepseek_key)
    providers = []
    if opencode_key and opencode_key.strip():
        providers.append(ProviderConfig(OPENCODE, opencode_base_url or OPENCODE_BASE_URL, opencode_key.strip(),
                                        opencode_model or OPENCODE_MODEL, {"User-Agent": user_agent}, True))
    if deepseek_key and deepseek_key.strip():
        providers.append(ProviderConfig(DEEPSEEK, deepseek_base_url or DEEPSEEK_BASE_URL, deepseek_key.strip(),
                                        deepseek_model or DEEPSEEK_MODEL))
    return providers


def providers_from_env(user_agent: str, *, deepseek_base_url: str | None = None, deepseek_model: str | None = None,
                       opencode_model: str | None = None,
                       env: Mapping[str, str] | None = None) -> list[ProviderConfig]:
    """评测工具用：服务走 Settings，不走这里。"""
    env = profile_environment(os.environ if env is None else env)
    return resolve_providers(user_agent=user_agent, opencode_key=env.get("OPENCODE_API_KEY"),
                             deepseek_key=env.get("DEEPSEEK_API_KEY"),
                             opencode_base_url=env.get("OPENCODE_BASE_URL"),
                             opencode_model=opencode_model or env.get("OPENCODE_MODEL"),
                             deepseek_base_url=deepseek_base_url,
                             deepseek_model=deepseek_model or env.get("MODEL_NAME"),
                             release_profile=env.get(PROFILE_ENV))


def session_id(env: Mapping[str, str] | None = None) -> str:
    """这个进程的 x-opencode-session：配了 MODEL_SESSION_ID（评测的运行 ID）就用它，否则随机一个。"""
    env = os.environ if env is None else env
    return env.get("MODEL_SESSION_ID") or uuid.uuid4().hex


def conversation_session(conversation_id: str) -> str:
    """把会话 ID 转成发给供应商的值：同一会话稳定，不外传原值，也不会带进非法的请求头字符。"""
    return hashlib.sha256(conversation_id.encode()).hexdigest()[:32]


def build_models(configs: Sequence[ProviderConfig], *, fixed_session: str | None = None,
                 timeout_s: float = 60.0) -> list[OpenAICompatibleModel]:
    return [OpenAICompatibleModel(c.base_url, c.api_key, c.model, timeout_s, provider=c.name,
                                  headers=dict(c.headers), send_session=c.send_session,
                                  fixed_session=fixed_session)
            for c in configs]


def with_failover(models: Sequence, cooldown_s: float,
                  on_failover: Callable[[int | None], None] | None = None) -> tuple:
    """给每个供应商加上各自的重试和熔断；多于一个时再按顺序切换。返回（模型，熔断器）。

    只有一个供应商时不包 FailoverModel，行为和没有兜底时完全一样。
    """
    resilient = [ResilientModel(m, CircuitBreaker(cooldown_s)) for m in models]
    if len(resilient) == 1:
        return resilient[0], resilient[0].breaker
    return (FailoverModel(resilient, on_failover), BreakerGroup([m.breaker for m in resilient]))
