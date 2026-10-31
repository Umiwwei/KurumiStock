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

Java 要用 SPRING_FLYWAY_ENABLED=false 启动（现场库的表由评测框架建好，没有 Flyway 的历史表），
完整的启动步骤见 agent/evals/e2e.sh。

环境变量：EVAL_DB_URL（评测框架本来就要）、EVAL_AGENT_URL、EVAL_KURUMI_URL、EVAL_LIVE_DB、JWT_SECRET、AGENT_SERVICE_TOKEN。
EVAL_LIVE_DB 指向的库每次运行都会被强制删除重建，不要指向任何有用的库。
"""

from __future__ import annotations

import json
import os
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
    """HTTP 错误只取错误码：报告会作为 CI 产物上传，不记录响应体。"""
    try:
        data = json.loads(response.read())
    except (ValueError, httpx.StreamError):
        return None
    if isinstance(data, dict) and data.get("code") is not None:
        return str(data["code"])
    return None


def _usage(data: dict[str, Any]) -> Usage:
    return Usage(input_tokens=int(data.get("inputTokens") or 0),
                 output_tokens=int(data.get("outputTokens") or 0),
                 cached_tokens=int(data.get("cachedTokens") or 0))


def _add_usage(base: Usage, extra: Usage) -> Usage:
    return Usage(input_tokens=base.input_tokens + extra.input_tokens,
                 output_tokens=base.output_tokens + extra.output_tokens,
                 cached_tokens=base.cached_tokens + extra.cached_tokens)


def _apply_tool_result(calls: list[ToolCall], data: dict[str, Any]) -> None:
    """把 tool_result 事件补到对应的 tool_call 上（主动断开时没有 done.toolCalls，只能从事件还原）。"""
    name = str(data.get("name") or "")
    for call in reversed(calls):
        if call.name == name and call.error is None:
            call.ok = bool(data.get("ok", False))
            call.error = data.get("error")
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

    def __enter__(self) -> LiveClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.http.close()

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
            turn_usage = Usage()
            done: dict[str, Any] | None = None
            error_code: str | None = None
            received_response = False
            aborted = False
            body = {"message": user, **({"conversationId": cid} if cid else {})}
            try:
                with self.http.stream("POST", f"{self.agent_url}/v1/chat", json=body,
                                      headers={"Authorization": f"Bearer {self.token}"}) as response:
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
                            turn_calls.append(ToolCall(name=str(event.data.get("name") or ""),
                                                       args=dict(event.data.get("args") or {})))
                        elif event.kind == "tool_result":
                            _apply_tool_result(turn_calls, event.data)
                        elif event.kind == "error":
                            error_code = str(event.data.get("code") or "error")
                        elif event.kind == "done":
                            done = event.data
                        if stop_after_events is not None and count >= stop_after_events:
                            aborted = True
                            break
            except httpx.HTTPError as e:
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
            answer = str(done.get("answer", ""))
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

    def run(self, case: Case, session: Session) -> Transcript:
        with self.open(session) as client:
            return client.converse(case)

    def open(self, session: Session) -> LiveClient:
        """换现场库、签发身份、等 Java 恢复，返回可以连续对话的客户端（故障驱动用）。"""
        self._swap_live_db(session.db_url)
        token = self._token(session.db_url, session.username)
        http = httpx.Client(timeout=self.timeout_s)
        try:
            self._wait_for_backend(http, token)
        except BaseException:
            http.close()
            raise
        return LiveClient(http=http, agent_url=self.agent_url, token=token)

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
            try:
                status = http.get(url, headers=headers).status_code
            except httpx.TransportError:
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
    return LiveAgent(
        admin_db_url=admin,
        live_db=env.get("EVAL_LIVE_DB", "kurumi_eval_live"),
        agent_url=env.get("EVAL_AGENT_URL", "http://localhost:8000").rstrip("/"),
        kurumi_url=env.get("EVAL_KURUMI_URL", "http://localhost:8080").rstrip("/"),
        jwt_secret=env["JWT_SECRET"],
        service_token=env["AGENT_SERVICE_TOKEN"],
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
