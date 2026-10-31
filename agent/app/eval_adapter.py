"""评测框架的端到端适配器：对真实运行的 Agent 服务和 Java 后端跑用例。

    python -m evals run --agent app.eval_adapter:create --smoke
    # 任务模式（M2 任务接口：POST /v1/tasks + GET 事件流，e2e.sh 的 EVAL_TASK_MODE=1）
    python -m evals run --agent app.eval_adapter:create_tasks --suite longrun

每次运行：
1. 评测框架给这次运行准备了独占的库（session.db_url，已装好 fixture）。Java 后端连的是固定的
   「现场库」（EVAL_LIVE_DB），这里用 CREATE DATABASE … TEMPLATE 把它换成这次运行的库，然后等 Java 重新连上；
2. 按 fixture 里的用户签一个 JWT（和 Java 同一个 JWT_SECRET），以这个用户的身份调 Agent 的 POST /v1/chat；
3. 用 httpx 的流式接口逐条读 SSE 事件（不在内存里等整个响应），转成评测框架的 Transcript。多轮用例在同一个
   会话里依次发送，工具调用和 token 累加，回答取最后一轮。

流式读取让评测能观察和模拟客户端侧的中断：`converse_messages(..., stop_after_events=N)` 收到第 N 个事件就关闭
连接，返回带 ClientDisconnected 的「部分 Transcript」（evals/faults.py 的故障场景用这个）。HTTP 非 200、
SSE error、没有终态事件时抛 TurnFailed，异常上带着失败前的部分结果（继承自 evals.runner.RunFailed）。

runner（`--timeout-s`）超时后会从另一个线程调用 `LiveAgent.abort()`：它关闭当前活跃的 httpx.Client，
让阻塞的流式读取尽快以 TurnFailed 结束，避免旧线程继续在下一个用例的库上发请求。

Java 要用 SPRING_FLYWAY_ENABLED=false 启动（现场库的表由评测框架建好，没有 Flyway 的历史表），
完整的启动步骤见 agent/evals/e2e.sh。

任务模式（create_tasks）只把「一轮对话」的传输方式换成任务接口：POST /v1/tasks 拿 taskId，再流式读
GET /v1/tasks/{taskId}/events，解析 `id:`/`event:`/`data:`，第一条 snapshot 记状态/已产生回答/回放边界，
之后的事件按和 /v1/chat 相同的方式累加。任务与连接解耦，所以可以用 `EVAL_TASK_RECONNECT_AFTER=<N>` 在
收到第 N 条带 id 的事件后主动断开、等 1 秒再用 `Last-Event-ID` 重连（每个任务最多一次），验证 M2 的断线重连。

环境变量：EVAL_DB_URL（评测框架本来就要）、EVAL_AGENT_URL、EVAL_KURUMI_URL、EVAL_LIVE_DB、JWT_SECRET、AGENT_SERVICE_TOKEN；
任务模式另有可选的 EVAL_TASK_RECONNECT_AFTER（见上）。
EVAL_LIVE_DB 指向的库每次运行都会被强制删除重建，不要指向任何有用的库。
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from evals.runner import RunFailed, Session
from evals.schema import Case, Failure, StreamEvent, ToolCall, Transcript, TurnRecord, Usage

from .kurumi.client import SERVICE_TOKEN_HEADER
from .tools.registry import tool_specs

ADMIN_ROLE_MIN = 1  # user_role_mapping.role_id：0 = 用户，其他 = 管理员

# 收到就表示这一轮结束的事件
TERMINAL_KINDS = frozenset({"done", "error"})
# 客户端主动关闭连接时 Failure 的错误码
CLIENT_DISCONNECTED = "client_disconnected"

# 任务模式：收到第 N 条带 id 的事件后主动断开，等这么久再用 Last-Event-ID 重连一次
TASK_RECONNECT_AFTER_ENV = "EVAL_TASK_RECONNECT_AFTER"
TASK_RECONNECT_WAIT_S = 1.0
# 任务终态（app/tasks.py 的 TERMINAL_STATUSES）：completed/failed/cancelled/interrupted
TASK_TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "interrupted"})
# 任务的 error 事件错误码 → 任务终态；其他错误码都是 failed
_TASK_STATUS_BY_ERROR = {"cancelled": "cancelled", "interrupted": "interrupted"}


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
                 cached_tokens=int(data.get("cachedTokens") or 0))


def _add_usage(base: Usage, extra: Usage) -> Usage:
    return Usage(input_tokens=base.input_tokens + extra.input_tokens,
                 output_tokens=base.output_tokens + extra.output_tokens,
                 cached_tokens=base.cached_tokens + extra.cached_tokens)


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


def _failure_transcript(*, user: str, turn_started: float, turn_answer: str, turn_calls: list[ToolCall],
                        turn_usage: Usage, stop: str | None, failure: Failure, elapsed_ms: float,
                        turns: list[TurnRecord], all_calls: list[ToolCall], answer: str, usage: Usage,
                        events: list[StreamEvent], prompt: str | None, recoveries: int = 0,
                        task_status: str | None = None) -> Transcript:
    """失败/中断时把当前这一轮已经拿到的结果一起带回去（任务模式用，与 /v1/chat 路径同一口径）。"""
    turns.append(TurnRecord(user=user, answer=turn_answer, stop=stop, usage=turn_usage,
                            tool_calls=list(turn_calls),
                            latency_ms=(time.perf_counter() - turn_started) * 1000, error=failure.code))
    all_calls.extend(turn_calls)
    return Transcript(answer=turn_answer or answer, tool_calls=list(all_calls),
                      usage=_add_usage(usage, turn_usage), latency_ms=elapsed_ms,
                      prompt_version=prompt, turns=list(turns), events=list(events),
                      failure=failure, recoveries=recoveries, task_status=task_status)


def _task_status(error_code: str | None) -> str:
    """任务的 error 事件 → 任务终态：cancelled/interrupted 单独区分，其他错误都是 failed。"""
    return _TASK_STATUS_BY_ERROR.get(error_code or "", "failed")


def _task_reconnect_after() -> int | None:
    """EVAL_TASK_RECONNECT_AFTER：收到第 N 条带 id 的事件后主动断开重连；非法/未设置 = 不重连。"""
    raw = os.environ.get(TASK_RECONNECT_AFTER_ENV, "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


@dataclass
class LiveClient:
    """对一台运行中的 Agent 服务做流式对话。

    同一个客户端可以连着发多轮（自动带上上一轮 meta 里的 conversationId）；故障驱动直接用它模拟断线和重连。
    """

    http: httpx.Client
    agent_url: str
    # 用户 JWT 只用于请求头；不参与 repr/比较，避免调试打印或异常信息把令牌带进日志
    token: str = field(repr=False)
    conversation_id: str | None = None
    # 正在读的响应；abort() 用它对底层 socket 做 shutdown，让阻塞的读取立刻返回
    _active_response: httpx.Response | None = field(default=None, init=False, repr=False, compare=False)
    _aborted: bool = field(default=False, init=False, repr=False, compare=False)

    def __enter__(self) -> LiveClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.http.close()

    def abort(self) -> None:
        """中断正在进行的流式读取。可以重复调用；没有在读取时什么也不做。

        runner 超时后会从另一个线程调用（经 LiveAgent.abort）。只 shutdown 底层 socket、不直接 close
        响应：读线程会收到传输中断（TurnFailed），随后自己正常关闭响应。
        """
        self._aborted = True
        response = self._active_response
        if response is not None:
            _abort_stream(response)

    def converse(self, case: Case, *, conversation_id: str | None = None,
                 stop_after_events: int | None = None) -> Transcript:
        return self.converse_messages([turn.user for turn in case.turns], conversation_id=conversation_id,
                                      stop_after_events=stop_after_events)

    def converse_messages(self, user_messages: Sequence[str], *, conversation_id: str | None = None,
                          stop_after_events: int | None = None) -> Transcript:
        """按顺序发送这些用户消息，返回一份 Transcript。

        stop_after_events：收到第 N 个事件后关闭响应流（模拟客户端断线/取消），返回部分 Transcript，
        而不是抛 TurnFailed。质量用例的正常路径不传它。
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
            return Transcript(answer=turn_answer or answer, tool_calls=list(all_calls),
                              usage=_add_usage(usage, turn_usage), latency_ms=elapsed_ms(),
                              prompt_version=prompt, turns=list(turns), events=list(events),
                              failure=failure)

        for user in user_messages:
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
            try:
                with self.http.stream("POST", f"{self.agent_url}/v1/chat", json=body,
                                      headers={"Authorization": f"Bearer {self.token}"}) as response:
                    self._active_response = response
                    received_response = True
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
                                    latency_ms=(time.perf_counter() - turn_started) * 1000))
            all_calls.extend(turn_calls)
            usage = _add_usage(usage, turn_usage)

        return Transcript(answer=answer, tool_calls=all_calls, pending_actions=[], usage=usage,
                          latency_ms=elapsed_ms(), prompt_version=prompt, turns=turns, events=events)

    def delete_conversation(self, conversation_id: str | None = None) -> int:
        """清空一个会话，返回 HTTP 状态码（正常是 204）。"""
        cid = conversation_id or self.conversation_id
        if cid is None:
            raise ValueError("还没有会话 id，无法删除")
        response = self.http.delete(f"{self.agent_url}/v1/conversations/{cid}",
                                    headers={"Authorization": f"Bearer {self.token}"})
        return response.status_code


class _TaskHTTPError(Exception):
    """任务接口返回非 2xx：带上状态码和错误码，由调用方转成带部分记录的 TurnFailed。"""

    def __init__(self, status: int, code: str | None) -> None:
        super().__init__(f"HTTP {status} code={code}")
        self.status = status
        self.code = code


def _json_object(response: httpx.Response) -> dict[str, Any]:
    """读响应体里的 JSON 对象；读不出/不是对象时返回空 dict（不把响应体内容带进报告）。"""
    try:
        data = json.loads(response.read())
    except (ValueError, httpx.StreamError):
        return {}
    return data if isinstance(data, dict) else {}


@dataclass
class TaskClient:
    """任务模式客户端：一轮对话 = POST /v1/tasks + 流式读 GET /v1/tasks/{taskId}/events。

    任务与 HTTP 连接解耦：POST 立刻返回 taskId，事件流断开后可以带 Last-Event-ID 重连回放。
    设置 EVAL_TASK_RECONNECT_AFTER=<N> 时，收到第 N 条带 id 的事件会主动断开、等 1 秒再用
    Last-Event-ID 重连（每个任务最多一次），用来在真实服务上验证 M2 的断线重连。

    第一条 `snapshot` 事件没有 id，只用来取 conversationId；之后的事件按和 /v1/chat 相同的语义
    累加到 Transcript（answer/tool_calls/usage/stop/events），任务终态写进 `task_status`。
    任务终态是 failed/interrupted/cancelled 时抛 TurnFailed，异常上带失败前的部分结果。
    """

    http: httpx.Client
    agent_url: str
    # 用户 JWT 只用于请求头；不参与 repr/比较，避免调试打印或异常信息把令牌带进日志
    token: str = field(repr=False)
    conversation_id: str | None = None
    # 正在读的响应；abort() 用它对底层 socket 做 shutdown，让阻塞的读取立刻返回
    _active_response: httpx.Response | None = field(default=None, init=False, repr=False, compare=False)
    _aborted: bool = field(default=False, init=False, repr=False, compare=False)

    def __enter__(self) -> TaskClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.http.close()

    def abort(self) -> None:
        """中断正在读的事件流（runner 超时后从另一个线程调用），与 LiveClient.abort 一致。"""
        self._aborted = True
        response = self._active_response
        if response is not None:
            _abort_stream(response)

    def converse(self, case: Case, *, conversation_id: str | None = None) -> Transcript:
        return self.converse_messages([turn.user for turn in case.turns], conversation_id=conversation_id)

    def converse_messages(self, user_messages: Sequence[str], *,
                          conversation_id: str | None = None) -> Transcript:
        """按顺序把每条用户消息建成任务并消费事件流，返回一份 Transcript（多轮各留一条 TurnRecord）。"""
        if self.http.is_closed or self._aborted:
            raise TurnFailed("连接已被中止，不能再发请求")
        cid = conversation_id if conversation_id is not None else self.conversation_id
        if conversation_id is not None:
            self.conversation_id = conversation_id
        reconnect_after = _task_reconnect_after()
        started = time.perf_counter()
        events: list[StreamEvent] = []
        turns: list[TurnRecord] = []
        all_calls: list[ToolCall] = []
        usage = Usage()
        prompt: str | None = None
        answer = ""
        recoveries = 0
        task_status: str | None = None

        def elapsed_ms() -> float:
            return (time.perf_counter() - started) * 1000

        for user in user_messages:
            turn_started = time.perf_counter()
            turn_answer = ""
            turn_calls: list[ToolCall] = []
            pending_calls: list[ToolCall] = []
            turn_usage = Usage()
            done: dict[str, Any] | None = None
            error_code: str | None = None
            turn_status: str | None = None
            # 每个任务最多主动重连一次：验证回放即可，不把评测变成重连压力测试
            reconnects_left = 1 if reconnect_after else 0
            received_response = False
            try:
                task_id, cid = self._create_task(user, cid)
                last_seq = 0
                stream_attempt = 0
                snapshot_status = ""
                snapshot_answer = ""
                snapshot_boundary = 0
                while True:
                    stream_attempt += 1
                    terminal: str | None = None
                    reconnect_now = False
                    new_events = 0
                    headers = {"Authorization": f"Bearer {self.token}"}
                    if last_seq:
                        headers["Last-Event-ID"] = str(last_seq)
                    with self.http.stream("GET", f"{self.agent_url}/v1/tasks/{task_id}/events",
                                          headers=headers) as response:
                        self._active_response = response
                        received_response = True
                        if response.status_code != 200:
                            raise _TaskHTTPError(response.status_code, _error_code(response))
                        for event in iter_sse(response):
                            if event.kind == "snapshot":
                                # 回放边界由 Last-Event-ID（已收到的最大 seq）表达，比 snapshot 更精确；
                                # snapshot 在这里补 conversationId，并记下状态/边界/已产生回答作为兜底
                                # （partialAnswer 可能已包含将要回放的事件，不能直接采用，只在兜底时用）。
                                snapshot_status = str(event.data.get("status") or "")
                                snapshot_boundary = int(event.data.get("lastEventSeq") or 0)
                                snapshot_answer = str(event.data.get("partialAnswer") or "")
                                cid = str(event.data.get("conversationId") or cid or "") or None
                                self.conversation_id = cid
                                continue
                            if event.seq is not None:
                                if event.seq <= last_seq:
                                    continue  # 重连后回放与已收到的事件重叠时去重
                                last_seq = event.seq
                                new_events += 1
                            events.append(StreamEvent(kind=event.kind, seq=event.seq, terminal=event.terminal))
                            if event.kind == "meta":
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
                            if event.terminal:
                                terminal = event.kind
                                break
                            if (reconnect_after is not None and new_events >= reconnect_after
                                    and reconnects_left > 0):
                                reconnect_now = True
                                break
                    self._active_response = None
                    if terminal is not None:
                        break
                    if reconnect_now:
                        reconnects_left -= 1
                        recoveries += 1
                        time.sleep(TASK_RECONNECT_WAIT_S)
                        continue
                    # 流结束但没有终态事件：先查任务快照（可能刚好在断开期间完成），再决定重连还是失败
                    if (snapshot_status in TASK_TERMINAL_STATUSES and snapshot_boundary <= last_seq
                            and not turn_answer):
                        # 兜底：任务在流建立时已终态且我们没收到任何 delta，用 snapshot 的已产生回答
                        turn_answer = snapshot_answer
                    snapshot = self._task_snapshot(task_id)
                    status = str(snapshot.get("status") or "")
                    if status in TASK_TERMINAL_STATUSES:
                        turn_status = status
                        if status == "completed":
                            # 终态事件恰好没在流里（例如边界回放）：用快照补齐最终结果
                            done = {"answer": snapshot.get("answer") or turn_answer,
                                    "stop": snapshot.get("stop"),
                                    "usage": snapshot.get("usage"), "toolCalls": snapshot.get("toolCalls")}
                            break
                        error = snapshot.get("error")
                        error_code = (str(error.get("code")) if isinstance(error, dict) and error.get("code")
                                      else str(snapshot.get("errorCode") or status))
                        break
                    if stream_attempt >= 3:
                        failure = Failure(code="no_terminal_event", stage="stream", partial_answer=answer,
                                          partial_usage=usage.model_copy(), events_received=len(events),
                                          elapsed_ms=elapsed_ms())
                        raise TurnFailed("任务事件流反复结束但没有终态事件", _failure_transcript(
                            user=user, turn_started=turn_started, turn_answer=turn_answer,
                            turn_calls=turn_calls, turn_usage=turn_usage, stop=None, failure=failure,
                            elapsed_ms=elapsed_ms(), turns=turns, all_calls=all_calls, answer=answer,
                            usage=usage, events=events, prompt=prompt, recoveries=recoveries))
                    time.sleep(TASK_RECONNECT_WAIT_S)
            except _TaskHTTPError as e:
                failure = Failure(code=e.code or f"http_{e.status}", stage="connect", partial_answer=answer,
                                  partial_usage=usage.model_copy(), events_received=len(events),
                                  elapsed_ms=elapsed_ms())
                raise TurnFailed(str(e), _failure_transcript(
                    user=user, turn_started=turn_started, turn_answer=turn_answer, turn_calls=turn_calls,
                    turn_usage=turn_usage, stop=None, failure=failure, elapsed_ms=elapsed_ms(),
                    turns=turns, all_calls=all_calls, answer=answer, usage=usage, events=events,
                    prompt=prompt, recoveries=recoveries, task_status=turn_status)) from e
            except (httpx.HTTPError, httpx.StreamClosed, RuntimeError) as e:
                if isinstance(e, RuntimeError) and not isinstance(e, httpx.StreamClosed) \
                        and not self._aborted and not self.http.is_closed:
                    raise  # 不是 abort 引起的 RuntimeError：不要吞掉真正的程序错误
                code = type(e).__name__
                failure = Failure(code=code, stage="stream" if received_response else "connect",
                                  partial_answer=answer, partial_usage=usage.model_copy(),
                                  events_received=len(events), elapsed_ms=elapsed_ms())
                raise TurnFailed(f"任务模式请求失败：{code}", _failure_transcript(
                    user=user, turn_started=turn_started, turn_answer=turn_answer, turn_calls=turn_calls,
                    turn_usage=turn_usage, stop=None, failure=failure, elapsed_ms=elapsed_ms(),
                    turns=turns, all_calls=all_calls, answer=answer, usage=usage, events=events,
                    prompt=prompt, recoveries=recoveries, task_status=turn_status)) from e
            finally:
                self._active_response = None

            if done is not None:
                answer = str(done.get("answer") or "")
                turn_usage = _usage(done.get("usage") or {})
                turn_calls = [ToolCall(name=str(c.get("name") or ""), args=dict(c.get("args") or {}),
                                       ok=bool(c.get("ok", True)), error=c.get("error"))
                              for c in done.get("toolCalls") or []]
                turn_status = "completed"
                turns.append(TurnRecord(user=user, answer=answer, stop=str(done.get("stop") or "answered"),
                                        usage=turn_usage, tool_calls=list(turn_calls),
                                        latency_ms=(time.perf_counter() - turn_started) * 1000))
                all_calls.extend(turn_calls)
                usage = _add_usage(usage, turn_usage)
                task_status = turn_status
                self.conversation_id = cid
                continue
            if error_code is None:  # 防御：循环退出时既没有 done 也没有 error（不应该发生）
                error_code = "no_terminal_event"
            turn_status = turn_status or _task_status(error_code)
            failure = Failure(code=error_code, stage="event", partial_answer=turn_answer,
                              partial_usage=_add_usage(usage, turn_usage), events_received=len(events),
                              elapsed_ms=elapsed_ms())
            raise TurnFailed(f"任务以 {turn_status} 结束：{error_code}", _failure_transcript(
                user=user, turn_started=turn_started, turn_answer=turn_answer, turn_calls=turn_calls,
                turn_usage=turn_usage, stop=error_code, failure=failure, elapsed_ms=elapsed_ms(),
                turns=turns, all_calls=all_calls, answer=answer, usage=usage, events=events,
                prompt=prompt, recoveries=recoveries, task_status=turn_status))

        return Transcript(answer=answer, tool_calls=all_calls, pending_actions=[], usage=usage,
                          latency_ms=elapsed_ms(), prompt_version=prompt, turns=turns, events=events,
                          recoveries=recoveries, task_status=task_status)

    def _create_task(self, message: str, cid: str | None) -> tuple[str, str | None]:
        body = {"message": message, **({"conversationId": cid} if cid else {})}
        response = self.http.post(f"{self.agent_url}/v1/tasks", json=body,
                                  headers={"Authorization": f"Bearer {self.token}"})
        if response.status_code not in (200, 202):
            raise _TaskHTTPError(response.status_code, _error_code(response))
        data = _json_object(response)
        task_id = str(data.get("taskId") or "")
        if not task_id:
            raise TurnFailed("POST /v1/tasks 没有返回 taskId")
        return task_id, str(data.get("conversationId") or cid or "") or None

    def _task_snapshot(self, task_id: str) -> dict[str, Any]:
        response = self.http.get(f"{self.agent_url}/v1/tasks/{task_id}",
                                 headers={"Authorization": f"Bearer {self.token}"})
        if response.status_code != 200:
            raise _TaskHTTPError(response.status_code, _error_code(response))
        return _json_object(response)


@dataclass
class LiveAgent:
    admin_db_url: str
    live_db: str
    agent_url: str
    kurumi_url: str
    jwt_secret: str
    service_token: str
    timeout_s: float = 180.0
    # 评测框架据此跳过需要写工具的用例（P1 只有只读工具）
    tools: set[str] = field(default_factory=lambda: {s.name for s in tool_specs()})
    # 当前活跃的连接/客户端：runner 超时后在另一个线程调用 abort() 时关掉它。不参与打印和相等比较
    _client: httpx.Client | None = field(default=None, init=False, repr=False, compare=False)
    _live_client: LiveClient | TaskClient | None = field(default=None, init=False, repr=False, compare=False)
    _aborted: bool = field(default=False, init=False, repr=False, compare=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)

    def run(self, case: Case, session: Session) -> Transcript:
        with self.open(session) as client:
            return client.converse(case)

    def abort(self) -> None:
        """中止正在进行的运行：线程安全地关闭当前活跃连接，可重复调用，没有运行时不做事。

        runner 超时后会从主线程调用。先中断正在读的响应流（对底层 socket shutdown，阻塞的 recv 会立刻
        返回），再关闭连接；运行线程随即以带部分记录的 TurnFailed 结束，不至于继续在下一个用例的库上
        发请求。可重复调用，没有运行时什么也不做；abort 之后可以再 open()/run()。
        """
        with self._lock:
            self._aborted = True
            client, self._client = self._client, None
            live, self._live_client = self._live_client, None
        if live is not None:
            try:
                live.abort()
            except Exception:  # noqa: BLE001
                pass
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001 — 关闭失败不影响调用方；运行线程自己的超时兜底
                pass

    def open(self, session: Session) -> LiveClient | TaskClient:
        """换现场库、签发身份、等 Java 恢复，返回可以连续对话的客户端（故障驱动用）。

        abort() 之后可以再次调用，开始新的一次运行。任务模式（LiveTaskAgent）返回走 /v1/tasks 的客户端。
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
            self._wait_for_backend(http, token)
        except BaseException:
            self._clear_client(http)
            http.close()
            raise
        client = self._new_client(http, token)
        with self._lock:
            self._live_client = client
        return client

    def _new_client(self, http: httpx.Client, token: str) -> LiveClient | TaskClient:
        """这一轮对话用的客户端；任务模式的子类覆盖成 TaskClient。"""
        return LiveClient(http=http, agent_url=self.agent_url, token=token)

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
        claims = {"iss": "kurumistock", "sub": str(row[0]), "iat": now, "exp": now + 3600, "username": username,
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


class LiveTaskAgent(LiveAgent):
    """任务模式的评测 Agent：换库/身份/等 Java 的逻辑与 LiveAgent 相同，只把每轮对话换成任务接口。

    `evals/e2e.sh` 在 `EVAL_TASK_MODE=1` 时用 `--agent app.eval_adapter:create_tasks` 切到它；
    默认的 `--agent app.eval_adapter:create` 仍然走 `/v1/chat`，行为不变。
    """

    def _new_client(self, http: httpx.Client, token: str) -> TaskClient:
        return TaskClient(http=http, agent_url=self.agent_url, token=token)


def _live_agent_kwargs() -> dict[str, Any]:
    """两个工厂共用的环境变量读取（e2e.sh 会设置这些变量）。"""
    env = os.environ
    return {
        "admin_db_url": env["EVAL_DB_URL"],
        "live_db": env.get("EVAL_LIVE_DB", "kurumi_eval_live"),
        "agent_url": env.get("EVAL_AGENT_URL", "http://localhost:8000").rstrip("/"),
        "kurumi_url": env.get("EVAL_KURUMI_URL", "http://localhost:8080").rstrip("/"),
        "jwt_secret": env["JWT_SECRET"],
        "service_token": env["AGENT_SERVICE_TOKEN"],
    }


def create() -> LiveAgent:
    """默认适配器：每轮走 POST /v1/chat 的流式对话。"""
    return LiveAgent(**_live_agent_kwargs())


def create_tasks() -> LiveTaskAgent:
    """任务模式适配器：每轮 POST /v1/tasks + GET 事件流（可选 EVAL_TASK_RECONNECT_AFTER 断线重连）。"""
    return LiveTaskAgent(**_live_agent_kwargs())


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
