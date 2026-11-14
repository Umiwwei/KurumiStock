"""评测框架的端到端适配器：对真实运行的 Agent 服务和 Java 后端跑用例。

    python -m evals run --agent app.eval_adapter:create --smoke

每次运行：
1. 评测框架给这次运行准备了独占的库（session.db_url，已装好 fixture）。Java 后端连的是固定的
   「现场库」（EVAL_LIVE_DB），这里用 CREATE DATABASE … TEMPLATE 把它换成这次运行的库，然后等 Java 重新连上；
2. 按 fixture 里的用户签一个 JWT（和 Java 同一个 JWT_SECRET），以这个用户的身份调 Agent 的 POST /v1/chat；
3. 用 httpx 的流式接口逐条读 SSE 事件（不在内存里等整个响应），转成评测框架的 Transcript。多轮用例在同一个
   会话里依次发送，工具调用和 token 累加，回答取最后一轮。

流式读取让评测能观察和模拟客户端侧的中断：`converse_messages(..., stop_after_events=N)` 收到第 N 个事件就关闭
连接，返回带 ClientDisconnected 的「部分 Transcript」（evals/faults.py 的故障场景用这个）。HTTP 非 200、
SSE error、没有终态事件时抛 TurnFailed，异常上带着失败前的部分结果（继承自 evals.runner.RunFailed）。

runner（`--timeout-s`）超时后会从另一个线程调用 `LiveAgent.abort()`：请求进行中时 shutdown 底层 socket，
让阻塞的流式读取尽快以 TurnFailed 结束，连接由读线程自己关闭；没有请求时直接关闭 httpx.Client。
避免旧线程继续在下一个用例的库上发请求。

Java 要用 SPRING_FLYWAY_ENABLED=false 启动（现场库的表由评测框架建好，没有 Flyway 的历史表），
完整的启动步骤见 agent/evals/e2e.sh。

长程用例（case.transport == "tasks"）走 POST /v1/tasks：`LiveClient.converse_task` 建任务后读事件流，
断线（含 Agent 被杀）后用最后收到的 seq 作 Last-Event-ID 重连；case.restart 时在收到第 N 个 tool_result 后
调用 LiveAgent.restarter（杀掉并重启 Agent；e2e.sh 用 evals/agent_proc.py 起 Agent 并设置
EVAL_AGENT_CONTROL_DIR 时才有）。

环境变量：EVAL_DB_URL（评测框架本来就要）、EVAL_AGENT_URL、EVAL_KURUMI_URL、EVAL_LIVE_DB、JWT_SECRET、AGENT_SERVICE_TOKEN、
EVAL_AGENT_CONTROL_DIR（可选，运行中重启用）。
EVAL_LIVE_DB 指向的库每次运行都会被强制删除重建，不要指向任何有用的库。
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import httpx
import jwt
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from evals.agent_proc import restarter_from_env
from evals.runner import RunFailed, Session
from evals.schema import Case, Citation, Failure, StreamEvent, ToolCall, Transcript, TurnRecord, Usage
from evals.user_sim import Simulator, drive

from .budget import priced_providers
from .config import MemorySettings, RagSettings, WriteToolSettings
from .kurumi.client import SERVICE_TOKEN_HEADER
from .model import merge_providers
from .tools.registry import tool_specs, write_tool_specs

ADMIN_ROLE_MIN = 1  # user_role_mapping.role_id：0 = 用户，其他 = 管理员

# 收到就表示这一轮结束的事件
TERMINAL_KINDS = frozenset({"done", "error"})
# 任务终态里评测框架认识的几种（evals/schema.py 的 TaskStatus）
TASK_STATUSES = frozenset({"completed", "cancelled", "failed", "interrupted"})
# 重启后重连事件流：这么久没有任何进展（含 Agent 一直起不来）就放弃
TASK_RESUME_TIMEOUT_S = 180.0
# 客户端主动关闭连接时 Failure 的错误码
CLIENT_DISCONNECTED = "client_disconnected"


class TurnFailed(RunFailed):
    """一轮对话失败。transcript 里带着失败前已经拿到的部分结果（见 evals.runner.RunFailed）。"""


@dataclass(frozen=True)
class SSEEvent:
    """一个解析好的 SSE 事件。seq 来自 `id:` 行，服务端没有事件 ID 时为 None。"""

    kind: str
    data: dict[str, Any]
    seq: int | None = None

    @property
    def terminal(self) -> bool:
        return self.kind in TERMINAL_KINDS


def parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    """离线解析一段完整的 SSE 文本（录像/兼容测试用）。流式读取用 iter_sse，带事件 ID。"""
    events = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        kind, data = None, []
        for line in block.split("\n"):
            if line.startswith("event:"):
                kind = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
        if kind:
            events.append((kind, json.loads("\n".join(data) or "{}")))
    return events


def iter_sse(response: httpx.Response) -> Iterator[SSEEvent]:
    """增量解析一个还在接收的 SSE 响应：按行读到空行组成一个事件，收到一条 yield 一条。"""
    kind: str | None = None
    data: list[str] = []
    seq: int | None = None
    for line in response.iter_lines():
        if not line:
            if kind is not None:
                yield SSEEvent(kind, _sse_data(data), seq)
            kind, data, seq = None, [], None
            continue
        if line.startswith(":"):
            continue  # 注释/心跳
        name, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if name == "event":
            kind = value.strip()
        elif name == "data":
            data.append(value)
        elif name == "id":
            try:
                seq = int(value.strip())
            except ValueError:
                seq = None
    if kind is not None:  # 流结束但没有空行收尾
        yield SSEEvent(kind, _sse_data(data), seq)


def _sse_data(lines: list[str]) -> dict[str, Any]:
    try:
        value = json.loads("\n".join(lines) or "{}")
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _error_code(response: httpx.Response) -> str | None:
    """HTTP 错误只取错误码：报告会作为 CI 产物上传，不记录响应体。

    只接受字符串/整数形式的 code；对象、数组等结构一律当作没有错误码，避免把响应体内容带进报告。
    """
    try:
        data = json.loads(response.read())
    except (ValueError, httpx.StreamError):
        return None
    if not isinstance(data, dict):
        return None
    code = data.get("code")
    if isinstance(code, bool) or not isinstance(code, (str, int)):
        return None
    return str(code)


def _usage(data: dict[str, Any]) -> Usage:
    return Usage(input_tokens=int(data.get("inputTokens") or 0),
                 output_tokens=int(data.get("outputTokens") or 0),
                 cached_tokens=int(data.get("cachedTokens") or 0),
                 providers=priced_providers(data.get("providers") or {}))


def _add_usage(base: Usage, extra: Usage) -> Usage:
    providers: dict[str, dict[str, float]] = {}
    merge_providers(providers, base.providers)
    merge_providers(providers, extra.providers)
    return Usage(input_tokens=base.input_tokens + extra.input_tokens,
                 output_tokens=base.output_tokens + extra.output_tokens,
                 cached_tokens=base.cached_tokens + extra.cached_tokens,
                 providers=providers)


def _billing(usage: Usage) -> dict[str, Any]:
    """Transcript 的费用字段。done 里没有供应商信息时（服务没打开 AGENT_REPORT_PROVIDER_USAGE）一律留空，
    而不是报 0：测不出来和没花钱是两回事，Expect.max_cost_cny 会因此失败。"""
    if not usage.providers:
        return {}
    entries = usage.providers.values()
    names = list(usage.providers)
    return {"provider": names[0] if len(names) == 1 else "mixed",
            "provider_switched": len(names) > 1 or any(e.get("failovers") for e in entries),
            "quota_usd": sum(e.get("quotaUsd", 0) for e in entries),
            "cost_cny": Decimal(str(sum(e.get("costCny", 0) for e in entries))),
            "cost_cny_idle": Decimal(str(sum(e.get("costCnyIdle", 0) for e in entries)))}


def _citations(data: Any) -> list[Citation]:
    """done.citations → Citation 列表（P2 引用）。结构不对或缺 id 的条目跳过，不把原始事件塞进报告。"""
    citations: list[Citation] = []
    for item in data or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        score = item.get("score")
        citations.append(Citation(id=str(item["id"]), title=str(item.get("title") or ""),
                                  score=float(score) if isinstance(score, (int, float)) else None))
    return citations


# 从 httpx 的响应流一路找到 httpcore 底层 socket 的私有属性名（uv.lock 固定了 httpx/httpcore 版本）
_STREAM_LINKS = ("_stream", "_httpcore_stream", "_connection", "_network_stream", "_sock")


def _stream_sockets(root: Any, max_depth: int = 6) -> list[socket.socket]:
    """沿着 httpx/httpcore 的流对象找底层 socket。找不到时返回空列表。"""
    found: list[socket.socket] = []
    seen: set[int] = set()
    stack = [(root, 0)]
    while stack:
        obj, depth = stack.pop()
        if obj is None or depth > max_depth or id(obj) in seen:
            continue
        seen.add(id(obj))
        if isinstance(obj, socket.socket):
            found.append(obj)
            continue
        for name in _STREAM_LINKS:
            try:
                stack.append((getattr(obj, name, None), depth + 1))
            except Exception:  # noqa: BLE001 — 私有属性探测：取不到就跳过
                continue
    return found


def _abort_stream(response: httpx.Response) -> None:
    """让正在阻塞读取的响应流立刻结束。

    httpx/httpcore 没有公开的「中断进行中的读取」接口：只 close() httpx.Client 时，已经借出的连接不会
    被关掉，读线程会一直阻塞在 recv 上。这里对底层 socket 做 shutdown（不是 close），阻塞的 recv 会立刻
    返回，读线程随后把这次读取当成传输中断（TurnFailed）。httpx/httpcore 版本由 uv.lock 锁定；
    取不到底层 socket 时什么也不做，靠客户端自己的超时兜底。
    """
    for sock in _stream_sockets(getattr(response, "stream", None)):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def _apply_tool_result(pending: list[ToolCall], data: dict[str, Any]) -> None:
    """把 tool_result 事件补到最早一个还没完成的同名 tool_call 上。

    主动断开时没有 done.toolCalls，只能从事件还原；按 FIFO 匹配，同名工具调用两次也不会错配
    （成功结果的 error 也是 None，不能用 error 判断是否已收到结果）。
    """
    name = str(data.get("name") or "")
    for index, call in enumerate(pending):
        if call.name == name:
            call.ok = bool(data.get("ok", False))
            call.error = data.get("error")
            del pending[index]
            return


@dataclass
class LiveClient:
    """对一台运行中的 Agent 服务做流式对话。

    同一个客户端可以连着发多轮（自动带上上一轮 meta 里的 conversationId）；故障驱动直接用它模拟断线和重连。
    """

    http: httpx.Client
    agent_url: str
    token: str
    conversation_id: str | None = None
    # 正在读的响应；abort() 用它对底层 socket 做 shutdown，让阻塞的读取立刻返回
    _active_response: httpx.Response | None = field(default=None, init=False, repr=False, compare=False)
    # 请求已经发出、还没读完（响应头可能还没到，这时 _active_response 还是 None）
    _requesting: bool = field(default=False, init=False, repr=False, compare=False)
    _aborted: bool = field(default=False, init=False, repr=False, compare=False)
    # 最近一次 converse_task 的运行证据（见 converse_task）
    task_evidence: dict[str, Any] = field(default_factory=dict, init=False, repr=False, compare=False)

    def __enter__(self) -> LiveClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.http.close()

    def abort(self) -> bool:
        """中断正在进行的流式读取。可以重复调用；没有在读取时什么也不做。返回是否有请求正在进行。

        runner 超时后会从另一个线程调用（经 LiveAgent.abort）。只 shutdown 底层 socket、不直接 close
        响应：读线程会收到传输中断（TurnFailed），随后自己正常关闭响应。响应头还没到时没有 socket 可以
        shutdown，读线程拿到响应后会自己检查 _aborted；响应头一直不到就只能等读超时（timeout_s）。
        """
        self._aborted = True
        response = self._active_response
        if response is not None:
            _abort_stream(response)
        return self._requesting

    def converse(self, case: Case, *, conversation_id: str | None = None,
                 stop_after_events: int | None = None, restart: Callable[[], None] | None = None) -> Transcript:
        if case.transport == "tasks":
            if len(case.turns) != 1:
                raise ValueError("transport: tasks 的用例目前只支持单轮")
            if case.restart is not None and restart is None:
                raise TurnFailed("这条用例要在运行中重启 Agent，但没有配置重启控制（EVAL_AGENT_CONTROL_DIR）")
            # 没有重启要求的用例不重启：restart 是评测环境提供的能力，不是每条用例都要用
            return self.converse_task(case.turns[0].user, conversation_id=conversation_id,
                                      restart=restart if case.restart is not None else None,
                                      restart_after_tool_calls=case.restart.after_tool_calls if case.restart else 1)
        return self.converse_messages([turn.user for turn in case.turns], conversation_id=conversation_id,
                                      stop_after_events=stop_after_events,
                                      new_conversation=[turn.new_conversation for turn in case.turns])

    def converse_messages(self, user_messages: Sequence[str], *, conversation_id: str | None = None,
                          stop_after_events: int | None = None,
                          new_conversation: Sequence[bool] = ()) -> Transcript:
        """按顺序发送这些用户消息，返回一份 Transcript。

        stop_after_events：收到第 N 个事件后关闭响应流（模拟客户端断线/取消），返回部分 Transcript，
        而不是抛 TurnFailed。质量用例的正常路径不传它。
        new_conversation：和 user_messages 一一对应，为 True 的那一轮不带 conversationId，开一个新会话
        （长期记忆用例验证跨对话记住，P3）。
        """
        if self.http.is_closed or self._aborted:
            raise TurnFailed("连接已被中止，不能再发请求")
        cid = conversation_id if conversation_id is not None else self.conversation_id
        if conversation_id is not None:
            self.conversation_id = conversation_id
        started = time.perf_counter()
        events: list[StreamEvent] = []
        turns: list[TurnRecord] = []
        all_calls: list[ToolCall] = []
        all_actions: list[dict[str, Any]] = []
        usage = Usage()
        prompt: str | None = None
        answer = ""

        def elapsed_ms() -> float:
            return (time.perf_counter() - started) * 1000

        def failure_transcript(*, user: str, turn_started: float, turn_answer: str,
                               turn_calls: list[ToolCall], turn_usage: Usage, stop: str | None,
                               failure: Failure) -> Transcript:
            """失败/中断时把当前这一轮已经拿到的结果一起带回去。"""
            turns.append(TurnRecord(user=user, answer=turn_answer, stop=stop, usage=turn_usage,
                                    tool_calls=list(turn_calls),
                                    latency_ms=(time.perf_counter() - turn_started) * 1000,
                                    error=failure.code))
            all_calls.extend(turn_calls)
            total = _add_usage(usage, turn_usage)
            return Transcript(answer=turn_answer or answer, tool_calls=list(all_calls),
                              usage=total, latency_ms=elapsed_ms(),
                              prompt_version=prompt, turns=list(turns), events=list(events),
                              failure=failure, **_billing(total))

        for index, user in enumerate(user_messages):
            if index < len(new_conversation) and new_conversation[index]:
                cid = None
            turn_started = time.perf_counter()
            turn_answer = ""
            turn_calls: list[ToolCall] = []
            pending_calls: list[ToolCall] = []  # 还没收到 tool_result 的调用，按到达顺序匹配
            turn_usage = Usage()
            done: dict[str, Any] | None = None
            error_code: str | None = None
            received_response = False
            aborted = False
            body = {"message": user, **({"conversationId": cid} if cid else {})}
            # 先标记、再检查 _aborted；abort() 的顺序相反。这样两边至少有一边能看到对方
            self._requesting = True
            try:
                if self._aborted:
                    raise RuntimeError("连接已被中止")  # 走下面的 except，带上前几轮的部分结果
                with self.http.stream("POST", f"{self.agent_url}/v1/chat", json=body,
                                      headers={"Authorization": f"Bearer {self.token}"}) as response:
                    self._active_response = response
                    received_response = True
                    if self._aborted:
                        raise RuntimeError("连接已被中止")
                    if response.status_code != 200:
                        # 不记录响应体，只保留状态码和错误码
                        code = _error_code(response)
                        failure = Failure(code=code or f"http_{response.status_code}", stage="connect",
                                          partial_answer=answer, partial_usage=usage.model_copy(),
                                          events_received=len(events), elapsed_ms=elapsed_ms())
                        raise TurnFailed(f"HTTP {response.status_code} code={code}",
                                         failure_transcript(user=user, turn_started=turn_started,
                                                            turn_answer=turn_answer, turn_calls=turn_calls,
                                                            turn_usage=turn_usage, stop=None, failure=failure))
                    count = 0
                    for event in iter_sse(response):
                        count += 1
                        events.append(StreamEvent(kind=event.kind, seq=event.seq, terminal=event.terminal))
                        if event.kind == "meta":
                            cid = str(event.data.get("conversationId") or cid or "") or None
                            self.conversation_id = cid
                            prompt = str(event.data.get("prompt") or prompt or "") or None
                        elif event.kind == "delta":
                            turn_answer += str(event.data.get("text") or "")
                        elif event.kind == "tool_call":
                            call = ToolCall(name=str(event.data.get("name") or ""),
                                            args=dict(event.data.get("args") or {}))
                            turn_calls.append(call)
                            pending_calls.append(call)
                        elif event.kind == "tool_result":
                            _apply_tool_result(pending_calls, event.data)
                        elif event.kind == "error":
                            error_code = str(event.data.get("code") or "error")
                        elif event.kind == "done":
                            done = event.data
                        if stop_after_events is not None and count >= stop_after_events:
                            aborted = True
                            break
            except (httpx.HTTPError, httpx.StreamClosed, RuntimeError) as e:
                if isinstance(e, RuntimeError) and not isinstance(e, httpx.StreamClosed) \
                        and not self._aborted and not self.http.is_closed:
                    raise  # 不是 abort 引起的 RuntimeError：不要吞掉真正的程序错误
                # with 之前出错是连不上（connect），已经开始读流之后出错是传输中断（stream）
                code = type(e).__name__
                failure = Failure(code=code, stage="stream" if received_response else "connect",
                                  partial_answer=answer, partial_usage=usage.model_copy(),
                                  events_received=len(events), elapsed_ms=elapsed_ms())
                raise TurnFailed(f"请求 Agent 失败：{code}",
                                 failure_transcript(user=user, turn_started=turn_started,
                                                    turn_answer=turn_answer, turn_calls=turn_calls,
                                                    turn_usage=turn_usage, stop=None,
                                                    failure=failure)) from e
            finally:
                self._active_response = None
                self._requesting = False

            if aborted:
                # 客户端主动关闭：算一次成功读取的部分结果，不抛异常，由调用方决定怎么断言
                answer = turn_answer
                failure = Failure(code=CLIENT_DISCONNECTED, stage="stream", partial_answer=turn_answer,
                                  partial_usage=_add_usage(usage, turn_usage),
                                  events_received=len(events), elapsed_ms=elapsed_ms())
                return failure_transcript(user=user, turn_started=turn_started, turn_answer=turn_answer,
                                          turn_calls=turn_calls, turn_usage=turn_usage, stop=None,
                                          failure=failure)
            if error_code is not None:
                raise TurnFailed(f"Agent 返回错误 {error_code}",
                                 failure_transcript(user=user, turn_started=turn_started,
                                                    turn_answer=turn_answer, turn_calls=turn_calls,
                                                    turn_usage=turn_usage, stop=error_code,
                                                    failure=Failure(code=error_code, stage="event",
                                                                    partial_answer=turn_answer,
                                                                    partial_usage=_add_usage(usage, turn_usage),
                                                                    events_received=len(events),
                                                                    elapsed_ms=elapsed_ms())))
            if done is None:
                raise TurnFailed("事件流没有 done",
                                 failure_transcript(user=user, turn_started=turn_started,
                                                    turn_answer=turn_answer, turn_calls=turn_calls,
                                                    turn_usage=turn_usage, stop=None,
                                                    failure=Failure(code="no_terminal_event", stage="stream",
                                                                    partial_answer=turn_answer,
                                                                    partial_usage=_add_usage(usage, turn_usage),
                                                                    events_received=len(events),
                                                                    elapsed_ms=elapsed_ms())))
            answer = str(done.get("answer") or "")
            turn_usage = _usage(done.get("usage") or {})
            turn_calls = [ToolCall(name=str(c.get("name") or ""), args=dict(c.get("args") or {}),
                                   ok=bool(c.get("ok", True)), error=c.get("error"))
                          for c in done.get("toolCalls") or []]
            turns.append(TurnRecord(user=user, answer=answer, stop=str(done.get("stop") or "answered"),
                                    usage=turn_usage, tool_calls=list(turn_calls),
                                    citations=_citations(done.get("citations")),
                                    latency_ms=(time.perf_counter() - turn_started) * 1000))
            all_calls.extend(turn_calls)
            all_actions.extend(dict(a) for a in done.get("pendingActions") or [])
            usage = _add_usage(usage, turn_usage)

        return Transcript(answer=answer, tool_calls=all_calls, pending_actions=all_actions, usage=usage,
                          latency_ms=elapsed_ms(), prompt_version=prompt, turns=turns, events=events,
                          **_billing(usage))

    # ---- 任务接口（/v1/tasks）：长程用例与重启恢复 ----

    def quota_used(self) -> int | None:
        """GET /v1/quota 的 usedTokens；读不到时返回 None（评测据此判断用量有没有被持久计入）。"""
        try:
            response = self.http.get(f"{self.agent_url}/v1/quota", headers={"Authorization": f"Bearer {self.token}"})
            return int(response.json()["usedTokens"]) if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return None

    def task_log(self, task_id: str) -> list[SSEEvent]:
        """从头回放一个已结束任务的全部事件（after=0），不含 snapshot（没有 seq）。"""
        events: list[SSEEvent] = []
        with self.http.stream("GET", f"{self.agent_url}/v1/tasks/{task_id}/events", params={"after": 0},
                              headers={"Authorization": f"Bearer {self.token}"}) as response:
            if response.status_code != 200:
                return events
            events.extend(e for e in iter_sse(response) if e.kind != "snapshot")
        return events

    def converse_task(self, message: str, *, conversation_id: str | None = None,
                      restart: Callable[[], None] | None = None, restart_after_tool_calls: int = 1,
                      resume_timeout_s: float = TASK_RESUME_TIMEOUT_S) -> Transcript:
        """用任务接口发一条消息并读到终态，返回 Transcript。

        POST /v1/tasks 建任务，再用事件流读；断线（含 Agent 被杀）后用最后收到的 seq 作 Last-Event-ID 重连，
        直到终态。restart 给了就在收到第 restart_after_tool_calls 个 tool_result 之后调用它（调用方负责杀掉并重启
        Agent、等它恢复健康），然后按游标重连——这是「运行中重启」场景。

        运行证据留在 self.task_evidence（只放计数、布尔值和 id，不放业务内容）：
        task_id、recovered_events、final_events（从头回放的日志里终结事件的条数）、cursor_resume（重连后的事件
        从游标之后紧接着开始、严格递增、没有重复）、reconnects、quota_delta_tokens。
        """
        if self.http.is_closed or self._aborted:
            raise TurnFailed("连接已被中止，不能再发请求")
        headers = {"Authorization": f"Bearer {self.token}"}
        started = time.perf_counter()
        self.task_evidence = {}
        quota_before = self.quota_used()
        cid = conversation_id if conversation_id is not None else self.conversation_id
        body = {"message": message, **({"conversationId": cid} if cid else {})}
        events: list[StreamEvent] = []
        answer = ""
        pending: list[ToolCall] = []
        calls: list[ToolCall] = []
        done: dict[str, Any] | None = None
        error_code: str | None = None
        last_seq = 0
        tool_results = 0
        recovered = 0
        reconnects = 0
        cursor: int | None = None  # 重启后重连用的游标
        after_cursor: list[int] = []  # 重连之后收到的 seq
        restart_pending = restart is not None
        prompt: str | None = None

        def elapsed_ms() -> float:
            return (time.perf_counter() - started) * 1000

        def partial(code: str, stage: str) -> Transcript:
            failure = Failure(code=code, stage=stage, partial_answer=answer, events_received=len(events),
                              elapsed_ms=elapsed_ms())
            turn = TurnRecord(user=message, answer=answer, stop=code, tool_calls=list(calls), error=code,
                              latency_ms=elapsed_ms())
            return Transcript(answer=answer, tool_calls=list(calls), latency_ms=elapsed_ms(), prompt_version=prompt,
                              turns=[turn], events=list(events), recoveries=recovered, failure=failure)

        self._requesting = True
        try:
            if self._aborted:
                raise TurnFailed("连接已被中止，不能再发请求")
            try:
                created = self.http.post(f"{self.agent_url}/v1/tasks", json=body,
                                         headers={**headers, "Idempotency-Key": uuid.uuid4().hex})
            except httpx.HTTPError as e:
                raise TurnFailed(f"创建任务失败：{type(e).__name__}", partial(type(e).__name__, "connect")) from e
            if created.status_code != 202:
                code = _error_code(created) or f"http_{created.status_code}"
                raise TurnFailed(f"创建任务被拒绝 HTTP {created.status_code} code={code}", partial(code, "connect"))
            task_id = str(created.json()["taskId"])
            self.conversation_id = str(created.json().get("conversationId") or cid or "") or None
            deadline = time.monotonic() + resume_timeout_s
            while done is None and error_code is None:
                self._check_task_deadline(deadline, partial)
                restart_now = False
                try:
                    with self.http.stream("GET", f"{self.agent_url}/v1/tasks/{task_id}/events",
                                          params={"after": last_seq}, headers=headers) as response:
                        self._active_response = response
                        if self._aborted:
                            raise TurnFailed("连接已被中止，不能再发请求")
                        if response.status_code != 200:
                            code = _error_code(response) or f"http_{response.status_code}"
                            if response.status_code in (404, 429) or response.status_code < 500:
                                raise TurnFailed(f"事件流被拒绝 HTTP {response.status_code} code={code}",
                                                 partial(code, "stream"))
                            raise httpx.TransportError(f"HTTP {response.status_code}")
                        for event in iter_sse(response):
                            if event.kind == "snapshot":
                                continue
                            if event.seq is not None:
                                last_seq = max(last_seq, event.seq)
                                if cursor is not None:
                                    after_cursor.append(event.seq)
                            events.append(StreamEvent(kind=event.kind, seq=event.seq, terminal=event.terminal))
                            deadline = time.monotonic() + resume_timeout_s  # 有进展就续期
                            if event.kind == "meta":
                                prompt = str(event.data.get("prompt") or prompt or "") or None
                            elif event.kind == "delta":
                                answer += str(event.data.get("text") or "")
                            elif event.kind == "answer_reset":
                                answer = ""
                            elif event.kind == "recovered":
                                recovered += 1
                            elif event.kind == "tool_call":
                                call = ToolCall(name=str(event.data.get("name") or ""),
                                                args=dict(event.data.get("args") or {}))
                                calls.append(call)
                                pending.append(call)
                            elif event.kind == "tool_result":
                                _apply_tool_result(pending, event.data)
                                tool_results += 1
                                if restart_pending and tool_results >= restart_after_tool_calls:
                                    restart_now = True
                                    break
                            elif event.kind == "error":
                                error_code = str(event.data.get("code") or "error")
                            elif event.kind == "done":
                                done = event.data
                            if event.terminal:
                                break
                except (httpx.HTTPError, httpx.StreamError) as e:
                    if self._aborted or self.http.is_closed:
                        raise TurnFailed("运行已被中止", partial(type(e).__name__, "stream")) from e
                    reconnects += 1
                    time.sleep(1.0)  # Agent 正在重启：等一会儿再按游标重连
                    continue
                finally:
                    self._active_response = None
                if not restart_now and done is None and error_code is None:
                    time.sleep(1.0)  # 流正常结束却没有终态：退避后按游标重连，不空转
                if restart_now:
                    restart_pending = False
                    cursor = last_seq
                    try:
                        restart()  # 杀掉并重启 Agent，返回时已经健康
                    except (TimeoutError, OSError) as e:
                        raise TurnFailed(f"重启 Agent 失败：{type(e).__name__}",
                                         partial("restart_failed", "stream")) from e
                    reconnects += 1
                    deadline = time.monotonic() + resume_timeout_s  # 重启耗时不算「没有进展」
            try:
                final_events = sum(e.terminal for e in self.task_log(task_id))
                status = self.http.get(f"{self.agent_url}/v1/tasks/{task_id}", headers=headers).json().get("status")
            except (httpx.HTTPError, ValueError) as e:
                raise TurnFailed(f"读取任务终态失败：{type(e).__name__}", partial(type(e).__name__, "stream")) from e
        finally:
            self._requesting = False
        quota_after = self.quota_used()
        self.task_evidence = {
            "task_id": task_id, "recovered_events": recovered, "final_events": final_events, "reconnects": reconnects,
            "cursor_resume": (None if cursor is None else bool(after_cursor) and after_cursor[0] == cursor + 1
                              and all(a < b for a, b in zip(after_cursor, after_cursor[1:], strict=False))),
            "quota_delta_tokens": (quota_after - quota_before
                                   if quota_after is not None and quota_before is not None else None),
        }
        if error_code is not None:
            failed = partial(error_code, "event")
            failed.task_status = status if status in TASK_STATUSES else None
            failed.quota_delta_tokens = self.task_evidence["quota_delta_tokens"]
            raise TurnFailed(f"Agent 返回错误 {error_code}", failed)
        usage = _usage(done.get("usage") or {})
        turn_calls = [ToolCall(name=str(c.get("name") or ""), args=dict(c.get("args") or {}),
                               ok=bool(c.get("ok", True)), error=c.get("error")) for c in done.get("toolCalls") or []]
        final_answer = str(done.get("answer") or "")
        turn = TurnRecord(user=message, answer=final_answer, stop=str(done.get("stop") or "answered"), usage=usage,
                          tool_calls=list(turn_calls), citations=_citations(done.get("citations")),
                          latency_ms=elapsed_ms())
        return Transcript(answer=final_answer, tool_calls=turn_calls,
                          pending_actions=[dict(a) for a in done.get("pendingActions") or []], usage=usage,
                          latency_ms=elapsed_ms(), prompt_version=prompt, turns=[turn], events=events,
                          task_status=status if status in TASK_STATUSES else None, recoveries=recovered,
                          quota_delta_tokens=self.task_evidence["quota_delta_tokens"], **_billing(usage))

    def _check_task_deadline(self, deadline: float, partial: Callable[[str, str], Transcript]) -> None:
        if self._aborted:
            raise TurnFailed("运行已被中止", partial("aborted", "stream"))
        if time.monotonic() >= deadline:
            raise TurnFailed("等待任务事件超时", partial("task_stream_timeout", "timeout"))

    def delete_conversation(self, conversation_id: str | None = None) -> int:
        """清空一个会话，返回 HTTP 状态码（正常是 204）。"""
        cid = conversation_id or self.conversation_id
        if cid is None:
            raise ValueError("还没有会话 id，无法删除")
        self._requesting = True
        try:
            response = self.http.delete(f"{self.agent_url}/v1/conversations/{cid}",
                                        headers={"Authorization": f"Bearer {self.token}"})
        finally:
            self._requesting = False
        return response.status_code


@dataclass
class LiveAgent:
    admin_db_url: str
    live_db: str
    agent_url: str
    kurumi_url: str
    jwt_secret: str
    service_token: str
    timeout_s: float = 180.0
    jwt_issuer: str = "kurumistock"
    # 运行中重启 Agent（杀掉进程并等它恢复健康）的控制：e2e.sh 用 evals/agent_proc.py 起 Agent 时才有；
    # None 时带 restart 的用例以明确的错误失败，不静默跳过
    restarter: Callable[[], None] | None = None
    # 评测框架据此跳过需要写工具的用例（P1 只有只读工具）
    tools: set[str] = field(default_factory=lambda: {s.name for s in tool_specs()})
    # 可选能力：RAG_ENABLED=true 时才声明 "rag"、MEMORY_ENABLED=true 时才声明 "memory"，
    # 否则需要它们的用例（Case.requires）跳过并记进 report.skipped
    capabilities: set[str] = field(default_factory=set)
    # 当前活跃的连接/客户端：runner 超时后在另一个线程调用 abort() 时中断它。不参与打印和相等比较
    _client: httpx.Client | None = field(default=None, init=False, repr=False, compare=False)
    _live_client: LiveClient | None = field(default=None, init=False, repr=False, compare=False)
    _aborted: bool = field(default=False, init=False, repr=False, compare=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)

    def run(self, case: Case, session: Session) -> Transcript:
        with self.open(session) as client:
            try:
                return client.converse(case, restart=self.restarter)
            finally:
                if "memory" in self.capabilities:
                    self._settle_memory(client)

    def run_dialog(self, case: Case, session: Session, simulator: Simulator) -> Transcript:
        """用户模拟用例：模拟器一句一句地说，都发在同一个会话里（LiveClient 记着 conversationId）。"""
        with self.open(session) as client:
            try:
                return drive(case.user_sim, simulator, lambda message: client.converse_messages([message]))
            finally:
                if "memory" in self.capabilities:
                    self._settle_memory(client)

    @staticmethod
    def _settle_memory(client: LiveClient) -> None:
        """长期记忆在每轮 done 之后后台抽取、写入。下一条用例会换掉现场库，所以先用 DELETE 会话等这个用户
        还没做完的抽取（Agent 侧有上限），免得这一条的写入落进下一条用例的库里。"""
        if client.conversation_id is None or client.http.is_closed or client._aborted:
            return
        try:
            client.delete_conversation()
        except (httpx.HTTPError, RuntimeError):  # RuntimeError：刚好被 abort() 关掉了连接
            pass

    def abort(self) -> None:
        """中止正在进行的运行：线程安全地关闭当前活跃连接，可重复调用，没有运行时不做事。

        runner 超时后会从主线程调用。请求进行中时只中断响应流（对底层 socket shutdown，阻塞的 recv 会
        立刻返回），运行线程随即以带部分记录的 TurnFailed 结束，不至于继续在下一个用例的库上发请求，连接由
        它退出时关闭。这时不能紧接着 close：macOS 上 close 会吞掉 shutdown 的唤醒，recv 要一直等到读超时。
        没有请求时直接关闭连接。可重复调用，没有运行时什么也不做；abort 之后可以再 open()/run()。
        """
        with self._lock:
            self._aborted = True
            client, self._client = self._client, None
            live, self._live_client = self._live_client, None
        requesting = False
        if live is not None:
            try:
                requesting = live.abort()
            except Exception:  # noqa: BLE001
                pass
        if client is not None and not requesting:
            try:
                client.close()
            except Exception:  # noqa: BLE001 — 关闭失败不影响调用方；运行线程自己的超时兜底
                pass

    def open(self, session: Session) -> LiveClient:
        """换现场库、签发身份、等 Java 恢复，返回可以连续对话的客户端（故障驱动用）。

        abort() 之后可以再次调用，开始新的一次运行。
        """
        with self._lock:
            self._aborted = False
            self._client = None
            self._live_client = None
        self._swap_live_db(session.db_url)
        self._check_aborted()
        token = self._token(session.db_url, session.username)
        self._check_aborted()
        http = httpx.Client(timeout=self.timeout_s)
        with self._lock:
            aborted = self._aborted
            if not aborted:
                self._client = http
        if aborted:
            http.close()
            raise TurnFailed("运行已被中止")
        try:
            delegated = http.post(f"{self.kurumi_url}/api/v1/agent/delegations",
                                  headers={"Authorization": f"Bearer {token}"})
            if delegated.status_code != 200:
                raise TurnFailed("Java 未能签发评测用 Agent 委托凭据")
            token = delegated.json()["token"]
            self._wait_for_backend(http, token)
        except BaseException:
            self._clear_client(http)
            http.close()
            raise
        client = LiveClient(http=http, agent_url=self.agent_url, token=token)
        with self._lock:
            self._live_client = client
        return client

    def _check_aborted(self) -> None:
        if self._aborted:
            raise TurnFailed("运行已被中止")

    def _clear_client(self, client: httpx.Client) -> None:
        with self._lock:
            if self._client is client:
                self._client = None

    def _converse(self, http: httpx.Client, case: Case, token: str, *,
                  conversation_id: str | None = None,
                  stop_after_events: int | None = None) -> Transcript:
        return LiveClient(http=http, agent_url=self.agent_url, token=token).converse(
            case, conversation_id=conversation_id, stop_after_events=stop_after_events)

    # ---- 准备数据和身份 ----

    def post_state_url(self, session: Session) -> str:
        """Java 写的是现场库，运行后的状态在那里；这次运行的库（session.db_url）没被动过。
        现场库要到下一次运行才会被换掉，所以 runner 在 run() 返回后读是安全的。"""
        params = conninfo_to_dict(session.db_url)
        params["dbname"] = self.live_db
        return make_conninfo(**params)

    def _swap_live_db(self, run_db_url: str) -> None:
        run_db = conninfo_to_dict(run_db_url)["dbname"]
        with psycopg.connect(self.admin_db_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(self.live_db)))
            conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(self.live_db), sql.Identifier(run_db)))

    def _token(self, run_db_url: str, username: str) -> str:
        with psycopg.connect(run_db_url) as conn:
            row = conn.execute(
                "SELECT u.user_id, COALESCE(MAX(r.role_id), 0) FROM users u "
                "LEFT JOIN user_role_mapping r ON r.user_id = u.user_id WHERE u.username = %s GROUP BY u.user_id",
                (username,)).fetchone()
        if row is None:
            raise ValueError(f"fixture 里没有用户 {username}")
        now = int(time.time())
        claims = {"iss": self.jwt_issuer, "sub": str(row[0]), "iat": now, "exp": now + 3600, "username": username,
                  "roles": ["USER", "ADMIN"] if row[1] >= ADMIN_ROLE_MIN else ["USER"]}
        return jwt.encode(claims, self.jwt_secret, algorithm="HS256")

    def _wait_for_backend(self, http: httpx.Client, token: str, attempts: int = 20) -> None:
        """换库后 Java 连接池里的旧连接都断了，等它重新连上再开始对话，免得第一次工具调用碰上 500。

        带着服务令牌和合法的用户 JWT 查账户，必须返回 200；401/403 说明令牌配错了，直接报错，不要等到对话时才发现。
        """
        url = f"{self.kurumi_url}/internal/agent/v1/account"
        headers = {SERVICE_TOKEN_HEADER: self.service_token, "Authorization": f"Bearer {token}"}
        status = None
        for _ in range(attempts):
            self._check_aborted()
            try:
                status = http.get(url, headers=headers, timeout=min(self.timeout_s, 5.0)).status_code
            except httpx.TransportError:
                # abort() 关掉连接后不要再慢慢重试
                self._check_aborted()
                status = None
            if status == 200:
                return
            if status in (401, 403):
                raise TurnFailed(f"Java 后端拒绝了评测的令牌（HTTP {status}），检查 JWT_SECRET 和 AGENT_SERVICE_TOKEN")
            time.sleep(0.5)
        raise TurnFailed(f"Java 后端在换库后没有恢复（最后一次 HTTP {status}）")


def create() -> LiveAgent:
    env = os.environ
    admin = env["EVAL_DB_URL"]
    # 能力和 Agent 服务读同一份 RAG 配置（RagSettings 只解析 RAG_* 环境变量）：
    # RAG_ENABLED=false 时没声明 "rag"，引用用例按能力跳过，冒烟其余用例照旧
    capabilities = {"rag"} if RagSettings().rag_enabled else set()
    # 写工具（P4）：Agent 服务和适配器读同一个环境变量。关闭时写操作用例跳过
    write_on = WriteToolSettings().write_tools_enabled
    if write_on:
        capabilities.add("write")
    # 记忆同理（MemorySettings 只解析 MEMORY_*）：MEMORY_ENABLED=false 时记忆用例和持久化注入红队用例跳过
    if MemorySettings().memory_enabled:
        capabilities.add("memory")
    return LiveAgent(
        admin_db_url=admin,
        live_db=env.get("EVAL_LIVE_DB", "kurumi_eval_live"),
        agent_url=env.get("EVAL_AGENT_URL", "http://localhost:8000").rstrip("/"),
        kurumi_url=env.get("EVAL_KURUMI_URL", "http://localhost:8080").rstrip("/"),
        jwt_secret=env["JWT_SECRET"],
        jwt_issuer=env.get("JWT_ISSUER", "kurumistock"),
        service_token=env["AGENT_SERVICE_TOKEN"],
        capabilities=capabilities,
        tools={s.name for s in (*tool_specs(), *(write_tool_specs() if write_on else ()))},
        restarter=restarter_from_env(env),
    )


def prepare_backend_env(admin_db_url: str, live_db: str) -> dict[str, str]:
    """建一个空的现场库（Java 启动时要能连上），返回 Java 连接它要用的环境变量。e2e.sh 调用。"""
    with psycopg.connect(admin_db_url, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(live_db)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(live_db)))
    p = conninfo_to_dict(admin_db_url)
    host, port = p.get("host", "localhost"), p.get("port", "5432")
    return {
        "DB_URL": f"jdbc:postgresql://{host}:{port}/{live_db}?currentSchema=biz&stringtype=unspecified",
        "DB_USERNAME": str(p.get("user", "")),
        "DB_PASSWORD": str(p.get("password", "")),
    }


if __name__ == "__main__":
    # python -m app.eval_adapter：输出 export 语句，供 e2e.sh 用 eval 读入
    import shlex

    values = prepare_backend_env(os.environ["EVAL_DB_URL"], os.environ.get("EVAL_LIVE_DB", "kurumi_eval_live"))
    print("\n".join(f"export {k}={shlex.quote(v)}" for k, v in values.items()))
