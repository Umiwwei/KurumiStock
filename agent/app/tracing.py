"""链路追踪（Langfuse）。配了 LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_HOST 才启用，否则什么也不做。

每轮对话一个 trace，每次模型调用一个 generation，每次工具调用一个 tool；都带上提示词的「名称@版本」。
工具结果（业务数据）不写进追踪，只记工具名、参数和成功与否。
"""

from __future__ import annotations

import logging
from typing import Any, Protocol

log = logging.getLogger(__name__)


class Span(Protocol):
    def child(self, name: str, kind: str, **fields: Any) -> Span: ...
    def end(self, **fields: Any) -> None: ...


class Tracer(Protocol):
    def turn(self, *, user_id: int, conversation_id: str, prompt_ref: str, input: str) -> Span: ...


class _NoopSpan:
    def child(self, name: str, kind: str, **fields: Any) -> _NoopSpan:
        return self

    def end(self, **fields: Any) -> None:
        pass


class NoopTracer:
    def turn(self, **_: Any) -> Span:
        return _NoopSpan()


class _LangfuseSpan:
    def __init__(self, observation: Any, prompt_ref: str):
        self._obs = observation
        self._prompt_ref = prompt_ref

    def child(self, name: str, kind: str, **fields: Any) -> Span:
        metadata = {**fields.pop("metadata", {}), "prompt": self._prompt_ref}
        try:
            obs = self._obs.start_observation(name=name, as_type=kind, metadata=metadata, **fields)
        except Exception:  # noqa: BLE001 — 追踪出错不影响对话
            log.warning("Langfuse 记录失败", exc_info=True)
            return _NoopSpan()
        return _LangfuseSpan(obs, self._prompt_ref)

    def end(self, **fields: Any) -> None:
        try:
            if fields:
                self._obs.update(**fields)
            self._obs.end()
        except Exception:  # noqa: BLE001
            log.warning("Langfuse 记录失败", exc_info=True)


class LangfuseTracer:
    def __init__(self, client: Any):
        self._client = client

    def turn(self, *, user_id: int, conversation_id: str, prompt_ref: str, input: str) -> Span:
        try:
            obs = self._client.start_observation(
                name="chat_turn", as_type="agent", input=input,
                metadata={"prompt": prompt_ref, "user_id": str(user_id), "conversation_id": conversation_id},
            )
        except Exception:  # noqa: BLE001
            log.warning("Langfuse 记录失败", exc_info=True)
            return _NoopSpan()
        return _LangfuseSpan(obs, prompt_ref)


def create_tracer(public_key: str | None, secret_key: str | None, host: str | None) -> Tracer:
    if not (public_key and secret_key and host):
        return NoopTracer()
    try:
        from langfuse import Langfuse

        return LangfuseTracer(Langfuse(public_key=public_key, secret_key=secret_key, base_url=host))
    except Exception:  # noqa: BLE001 — 追踪是辅助功能，初始化失败不能拖垮对话
        log.warning("Langfuse 初始化失败，不记录追踪", exc_info=True)
        return NoopTracer()
