"""链路追踪（Langfuse）。配了 LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_HOST 才启用，否则什么也不做。

- 每轮对话一个 trace（chat_turn），每次模型调用一个 generation，每次工具调用一个 tool；都带上提示词的「名称@版本」。
- M3 起每个后台任务一个 trace（agent_task，见 app/tasks.py），记录排队/执行时长、取消延迟、token 费用、
  工具调用数和失败原因；session 仍是会话 id（propagate_attributes 的 session_id）。
- 工具结果（业务数据）不写进追踪，只记工具名、参数和成功与否。任务 trace 里不放 JWT/token。
- 追踪是辅助功能：任何追踪异常都降级为 no-op，不能影响对话或任务执行。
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
    def task(self, *, user_id: int, conversation_id: str, task_id: str, input: str) -> Span: ...


class _NoopSpan:
    def child(self, name: str, kind: str, **fields: Any) -> _NoopSpan:
        return self

    def end(self, **fields: Any) -> None:
        pass


class NoopTracer:
    def turn(self, **_: Any) -> Span:
        return _NoopSpan()

    def task(self, **_: Any) -> Span:
        return _NoopSpan()


class _LangfuseSpan:
    def __init__(self, observation: Any, prompt_ref: str | None, user_id: str, session_id: str):
        self._obs = observation
        self._prompt_ref = prompt_ref
        self._user_id = user_id
        self._session_id = session_id

    def child(self, name: str, kind: str, **fields: Any) -> Span:
        metadata = dict(fields.pop("metadata", {}))
        if self._prompt_ref is not None:
            metadata["prompt"] = self._prompt_ref
        try:
            from langfuse import propagate_attributes

            with propagate_attributes(user_id=self._user_id, session_id=self._session_id):
                obs = self._obs.start_observation(name=name, as_type=kind, metadata=metadata, **fields)
        except Exception:  # noqa: BLE001 — 追踪出错不影响对话
            log.warning("Langfuse 记录失败", exc_info=True)
            return _NoopSpan()
        return _LangfuseSpan(obs, self._prompt_ref, self._user_id, self._session_id)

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
            from langfuse import propagate_attributes

            # 每次创建 observation 时设置原生字段；不把 context 跨 SSE yield 保留。
            with propagate_attributes(user_id=str(user_id), session_id=conversation_id):
                obs = self._client.start_observation(
                    name="chat_turn", as_type="agent", input=input, metadata={"prompt": prompt_ref},
                )
        except Exception:  # noqa: BLE001
            log.warning("Langfuse 记录失败", exc_info=True)
            return _NoopSpan()
        return _LangfuseSpan(obs, prompt_ref, str(user_id), conversation_id)

    def task(self, *, user_id: int, conversation_id: str, task_id: str, input: str) -> Span:
        """每个后台任务一个 trace（agent_task，session = 会话）；metadata 只放 taskId，不放 JWT。"""
        try:
            from langfuse import propagate_attributes

            with propagate_attributes(user_id=str(user_id), session_id=conversation_id):
                obs = self._client.start_observation(
                    name="agent_task", as_type="agent", input=input, metadata={"taskId": task_id},
                )
        except Exception:  # noqa: BLE001 — 追踪出错不影响任务执行
            log.warning("Langfuse 记录失败", exc_info=True)
            return _NoopSpan()
        return _LangfuseSpan(obs, None, str(user_id), conversation_id)


def create_tracer(public_key: str | None, secret_key: str | None, host: str | None) -> Tracer:
    if not (public_key and secret_key and host):
        return NoopTracer()
    try:
        from langfuse import Langfuse

        return LangfuseTracer(Langfuse(public_key=public_key, secret_key=secret_key, base_url=host))
    except Exception:  # noqa: BLE001 — 追踪是辅助功能，初始化失败不能拖垮对话
        log.warning("Langfuse 初始化失败，不记录追踪", exc_info=True)
        return NoopTracer()
