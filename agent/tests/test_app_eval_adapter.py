import json
import threading

import httpx
import jwt
import pytest
from psycopg.conninfo import conninfo_to_dict

from app import eval_adapter
from app.eval_adapter import LiveAgent, LiveClient, TurnFailed, parse_sse
from evals.runner import RunFailed, Session
from evals.schema import Case
from tests.conftest import TEST_JWT_SECRET, TEST_SERVICE_TOKEN


def sse(*events, ids=None):
    parts = []
    for i, (kind, data) in enumerate(events):
        prefix = f"id: {ids[i]}\n" if ids is not None else ""
        parts.append(f"{prefix}event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n")
    return "".join(parts)


def agent():
    return LiveAgent("postgresql://x", "live", "http://agent", "http://kurumi", TEST_JWT_SECRET, TEST_SERVICE_TOKEN)


def case(*turns):
    return Case.model_validate({"id": "x-001", "title": "t", "suite": "tools", "source": "human",
                                "turns": [{"user": t} for t in turns], "expect": {"max_tool_calls": 9}})


def done(answer, calls=(), tokens=(10, 5, 0)):
    return ("done", {"answer": answer, "stop": "answered", "toolCalls": list(calls),
                     "usage": {"inputTokens": tokens[0], "outputTokens": tokens[1], "cachedTokens": tokens[2]}})


class ChunkedStream(httpx.SyncByteStream):
    """按给定的块逐块返回的响应体，用来验证适配器是边收边解析的。"""

    def __init__(self, chunks):
        self.chunks = [chunk.encode() if isinstance(chunk, str) else chunk for chunk in chunks]
        self.yielded = 0
        self.closed = False

    def __iter__(self):
        for chunk in self.chunks:
            self.yielded += 1
            yield chunk

    def close(self):
        self.closed = True


def chunked(body, size=7):
    return [body[i:i + size] for i in range(0, len(body), size)]


def streaming_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_parse_sse():
    text = sse(("meta", {"conversationId": "c"}), ("delta", {"text": "你"}))
    assert parse_sse(text) == [("meta", {"conversationId": "c"}), ("delta", {"text": "你"})]


def test_multi_turn_conversation_accumulates_tool_calls_and_usage():
    bodies = []
    call = {"name": "get_positions", "args": {}, "ok": True, "error": None}

    def handler(request):
        bodies.append(json.loads(request.content))
        answer = "一" if len(bodies) == 1 else "二"
        return httpx.Response(200, text=sse(("meta", {"conversationId": "c" * 32, "prompt": "system@1"}),
                                            done(answer, [call])))

    with streaming_client(handler) as http:
        t = agent()._converse(http, case("问一", "问二"), "tok")
    assert bodies == [{"message": "问一"}, {"message": "问二", "conversationId": "c" * 32}]
    assert t.answer == "二" and [c.name for c in t.tool_calls] == ["get_positions"] * 2
    assert (t.usage.input_tokens, t.usage.output_tokens) == (20, 10) and t.prompt_version == "system@1"
    assert t.pending_actions == []
    # 每一轮单独留一条记录（长程/多轮用例要用）
    assert [(r.user, r.answer, r.stop) for r in t.turns] == [("问一", "一", "answered"), ("问二", "二", "answered")]
    assert len(t.events) == 4 and [event.terminal for event in t.events] == [False, True] * 2


def test_sse_stream_is_parsed_incrementally_across_chunk_boundaries():
    """响应体按 7 字节切块、事件跨块时也能逐条解析出来。"""
    streams = []

    def handler(request):
        stream = ChunkedStream(chunked(sse(("meta", {"conversationId": "c" * 32, "prompt": "p"}),
                                             ("delta", {"text": "你"}),
                                             done("你好"))))
        streams.append(stream)
        return httpx.Response(200, stream=stream)

    with streaming_client(handler) as http:
        t = agent()._converse(http, case("问"), "tok")
    assert t.answer == "你好"
    assert [event.kind for event in t.events] == ["meta", "delta", "done"]
    assert t.events[-1].terminal is True and t.events[0].terminal is False
    assert streams[0].yielded == len(streams[0].chunks) and streams[0].closed


def test_sse_id_becomes_event_seq():
    ids = [3, 4, 5]
    body = sse(("meta", {"conversationId": "c" * 32}), ("delta", {"text": "你"}), done("你好"), ids=ids)

    with streaming_client(lambda request: httpx.Response(200, text=body)) as http:
        t = agent()._converse(http, case("问"), "tok")
    assert [event.seq for event in t.events] == ids
    assert [event.terminal for event in t.events] == [False, False, True]


def test_non_integer_event_id_is_none():
    body = "id: abc\nevent: meta\ndata: {\"conversationId\": \"" + "c" * 32 + "\"}\n\n" + sse(done("答"))

    with streaming_client(lambda request: httpx.Response(200, text=body)) as http:
        t = agent()._converse(http, case("问"), "tok")
    assert t.events[0].seq is None and t.events[1].seq is None


def test_client_disconnect_returns_partial_transcript():
    """收到第 N 个事件后关闭响应流：返回部分记录，不抛异常。"""
    body = sse(("meta", {"conversationId": "c" * 32, "prompt": "system@1"}),
               ("delta", {"text": "半截"}),
               ("delta", {"text": "回答"}),
               done("半截回答完整版"))
    streams = []

    def handler(request):
        stream = ChunkedStream(chunked(body, size=16))
        streams.append(stream)
        return httpx.Response(200, stream=stream)

    with streaming_client(handler) as http:
        t = agent()._converse(http, case("问"), "tok", stop_after_events=2)
    assert t.answer == "半截"
    assert t.prompt_version == "system@1"
    assert t.failure is not None
    assert (t.failure.code, t.failure.stage) == ("client_disconnected", "stream")
    assert t.failure.partial_answer == "半截"
    assert t.failure.events_received == 2
    assert [event.kind for event in t.events] == ["meta", "delta"]
    assert not any(event.terminal for event in t.events)
    assert t.turns[-1].stop is None and t.turns[-1].answer == "半截"
    # 提前关闭：响应流没有读完，但连接已经关掉了
    assert streams[0].closed and streams[0].yielded < len(streams[0].chunks)


def test_expectations_style_partial_transcript_has_no_done():
    body = sse(("meta", {"conversationId": "c" * 32}), ("delta", {"text": "一"}), ("delta", {"text": "二"}),
               done("一二"))

    with streaming_client(lambda request: httpx.Response(200, text=body)) as http:
        t = agent()._converse(http, case("问"), "tok", stop_after_events=1)
    assert t.answer == "" and t.failure.events_received == 1
    assert [event.kind for event in t.events] == ["meta"]


def test_same_name_tool_calls_are_matched_in_order():
    """同名工具调用两次时，tool_result 按 FIFO 补到各自的调用上（不用 error is None 猜）。"""
    body = sse(("meta", {"conversationId": "c" * 32}),
               ("tool_call", {"name": "get_positions", "args": {"page": 1}}),
               ("tool_result", {"name": "get_positions", "ok": False, "error": "first_error"}),
               ("tool_call", {"name": "get_positions", "args": {"page": 2}}),
               ("tool_result", {"name": "get_positions", "ok": True, "error": None}),
               ("delta", {"text": "继续"}), done("继续"))

    with streaming_client(lambda request: httpx.Response(200, text=body)) as http:
        t = agent()._converse(http, case("问"), "tok", stop_after_events=5)
    calls = t.tool_calls
    assert [call.args for call in calls] == [{"page": 1}, {"page": 2}]
    assert (calls[0].ok, calls[0].error) == (False, "first_error")
    assert (calls[1].ok, calls[1].error) == (True, None)
    assert t.failure is not None and t.failure.code == "client_disconnected"


def test_done_answer_none_becomes_empty_string():
    body = sse(("meta", {"conversationId": "c" * 32}),
               ("done", {"answer": None, "stop": "answered", "toolCalls": [],
                         "usage": {"inputTokens": 1, "outputTokens": 2, "cachedTokens": 0}}))

    with streaming_client(lambda request: httpx.Response(200, text=body)) as http:
        t = agent()._converse(http, case("问"), "tok")
    assert t.answer == "" and t.turns[-1].answer == ""


@pytest.mark.parametrize("code,message,stored", [
    ({"detail": "SECRET-TOKEN"}, "HTTP 429 code=None", "http_429"),
    (True, "HTTP 429 code=None", "http_429"),
    (42, "HTTP 429 code=42", "42"),
    ("rate_limited", "HTTP 429 code=rate_limited", "rate_limited"),
])
def test_error_code_accepts_only_scalars_and_never_leaks_body(code, message, stored):
    response = httpx.Response(429, json={"code": code, "detail": "SECRET-TOKEN"})
    with streaming_client(lambda request: response) as http, pytest.raises(TurnFailed) as e:
        agent()._converse(http, case("问"), "tok")
    assert str(e.value) == message
    assert e.value.transcript is not None
    assert e.value.transcript.failure.code == stored
    assert "SECRET-TOKEN" not in str(e.value)


def test_abort_without_running_is_noop_and_idempotent():
    live = agent()
    live.abort()
    live.abort()
    assert live._aborted is True and live._client is None


class HoldingStream(httpx.SyncByteStream):
    """先给一段响应，然后卡住，直到测试放行（模拟阻塞在 recv 上的读取）。"""

    def __init__(self, started, release):
        self.started, self.release = started, release

    def __iter__(self):
        yield sse(("meta", {"conversationId": "c", "prompt": "p"})).encode()
        self.started.set()
        assert self.release.wait(5)


def running_live_agent(handler):
    """一个 LiveAgent，后台线程正在用它的客户端对话；返回 (agent, client, thread, 线程里抛出的异常)。"""
    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = LiveClient(http=http, agent_url="http://agent", token="tok")
    live = agent()
    live._client, live._live_client = http, client
    errors = []

    def reader():
        with client:
            try:
                client.converse(case("问"))
            except TurnFailed as e:
                errors.append(e)

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    return live, client, thread, errors


def test_abort_during_read_shuts_down_stream_and_leaves_close_to_reader(monkeypatch):
    started, release = threading.Event(), threading.Event()
    shutdowns = []
    monkeypatch.setattr(eval_adapter, "_abort_stream", shutdowns.append)
    live, client, thread, errors = running_live_agent(
        lambda request: httpx.Response(200, stream=HoldingStream(started, release)))
    assert started.wait(5)
    live.abort()
    assert len(shutdowns) == 1
    assert not client.http.is_closed, "读取还在进行时不能关连接：macOS 上 close 会吞掉 shutdown 的唤醒"
    release.set()
    thread.join(5)
    assert not thread.is_alive() and errors
    assert client.http.is_closed


def test_abort_before_response_headers_stops_reader_when_they_arrive():
    entered, release = threading.Event(), threading.Event()

    def handler(request):
        entered.set()
        assert release.wait(5)
        return httpx.Response(200, text=sse(done("不应该读到")))

    live, client, thread, errors = running_live_agent(handler)
    assert entered.wait(5)
    live.abort()
    assert not client.http.is_closed
    release.set()
    thread.join(5)
    assert not thread.is_alive()
    assert errors and errors[0].transcript.answer == ""
    assert errors[0].transcript.failure.stage == "stream"
    assert client.http.is_closed


def test_abort_when_idle_closes_client():
    http = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    live = agent()
    live._client, live._live_client = http, LiveClient(http=http, agent_url="http://agent", token="tok")
    live.abort()
    assert http.is_closed


def test_abort_between_turns_does_not_send_next_turn_and_keeps_partial_result():
    requests = []
    client = None

    class AbortAfterBody(httpx.SyncByteStream):
        def __iter__(self):
            yield sse(("meta", {"conversationId": "c", "prompt": "p"}), done("第一轮")).encode()
            client.abort()  # 这一轮刚读完，下一轮不能再发

    def handler(request):
        requests.append(request)
        return httpx.Response(200, stream=AbortAfterBody())

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = LiveClient(http=http, agent_url="http://agent", token="tok")
        with pytest.raises(TurnFailed) as e:
            client.converse(case("一", "二"))
    assert len(requests) == 1
    assert e.value.transcript.turns[0].answer == "第一轮"


def test_abort_during_delete_leaves_close_to_caller():
    entered, release = threading.Event(), threading.Event()

    def handler(request):
        entered.set()
        assert release.wait(5)
        return httpx.Response(204)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = LiveClient(http=http, agent_url="http://agent", token="tok", conversation_id="c")
    live = agent()
    live._client, live._live_client = http, client
    statuses = []
    thread = threading.Thread(target=lambda: statuses.append(client.delete_conversation()), daemon=True)
    thread.start()
    assert entered.wait(5)
    live.abort()
    assert not http.is_closed
    release.set()
    thread.join(5)
    assert statuses == [204]
    http.close()


def test_settle_memory_skips_delete_after_abort():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = LiveClient(http=http, agent_url="http://agent", token="tok", conversation_id="c")
        client.abort()
        LiveAgent._settle_memory(client)
    assert requests == []


@pytest.mark.parametrize("response", [
    httpx.Response(429, json={"code": "rate_limited"}),
    httpx.Response(200, text=sse(("meta", {"conversationId": "c", "prompt": "p"}), ("error", {"code": "model_error"}))),
    httpx.Response(200, text=sse(("meta", {"conversationId": "c", "prompt": "p"}))),
])
def test_failed_turns_raise(response):
    with streaming_client(lambda request: response) as http, pytest.raises(TurnFailed):
        agent()._converse(http, case("问"), "tok")


def test_http_failure_message_has_only_status_and_code():
    response = httpx.Response(429, json={"code": "rate_limited", "detail": "内部细节"})
    with streaming_client(lambda request: response) as http, pytest.raises(TurnFailed) as e:
        agent()._converse(http, case("问"), "tok")
    assert str(e.value) == "HTTP 429 code=rate_limited"
    assert e.value.transcript is not None
    assert (e.value.transcript.failure.code, e.value.transcript.failure.stage) == ("rate_limited", "connect")
    assert "内部细节" not in str(e.value)


def test_sse_error_keeps_partial_result_and_stage():
    body = sse(("meta", {"conversationId": "c" * 32, "prompt": "p"}), ("delta", {"text": "答了一半"}),
               ("error", {"code": "model_error"}))

    with streaming_client(lambda request: httpx.Response(200, text=body)) as http, pytest.raises(TurnFailed) as e:
        agent()._converse(http, case("问"), "tok")
    transcript = e.value.transcript
    assert transcript is not None and transcript.answer == "答了一半"
    assert transcript.failure is not None
    assert (transcript.failure.code, transcript.failure.stage) == ("model_error", "event")
    assert transcript.terminal_stop == "model_error"
    assert transcript.turns[-1].error == "model_error"


def test_stream_without_done_raises_with_partial_transcript():
    body = sse(("meta", {"conversationId": "c" * 32}))

    with streaming_client(lambda request: httpx.Response(200, text=body)) as http, pytest.raises(TurnFailed) as e:
        agent()._converse(http, case("问"), "tok")
    transcript = e.value.transcript
    assert transcript is not None
    assert (transcript.failure.code, transcript.failure.stage) == ("no_terminal_event", "stream")
    assert transcript.terminal_stop is None and transcript.answer == ""


def test_connect_error_is_reported_as_connect_stage():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    with streaming_client(handler) as http, pytest.raises(TurnFailed) as e:
        agent()._converse(http, case("问"), "tok")
    assert e.value.transcript is not None
    assert e.value.transcript.failure.stage == "connect"


def test_turn_failed_is_a_run_failure():
    assert issubclass(TurnFailed, RunFailed)


def test_only_read_tools_are_declared(ds):
    assert agent().tools == {t.name for t in ds.tools.values() if t.kind == "read"}


def test_token_is_signed_for_the_fixture_user(eval_db, ds):
    case_ = ds.cases[0]
    with eval_db.case_db(case_) as url:
        claims = jwt.decode(agent()._token(url, "eval_bob"), TEST_JWT_SECRET, algorithms=["HS256"],
                            issuer="kurumistock")
    assert claims["sub"] == "1002" and claims["roles"] == ["USER"]


def test_wait_for_backend_requires_200_and_reports_bad_tokens(monkeypatch):
    import app.eval_adapter as adapter

    monkeypatch.setattr(adapter.time, "sleep", lambda s: None)
    codes = iter([500, 200])
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(next(codes)))) as http:
        agent()._wait_for_backend(http, "tok")
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401))) as http, \
            pytest.raises(TurnFailed, match="令牌"):
        agent()._wait_for_backend(http, "tok")


def test_new_conversation_turn_drops_the_conversation_id():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        cid = str(len(bodies)) * 32
        return httpx.Response(200, text=sse(("meta", {"conversationId": cid, "prompt": "system@1"}), done("好")))

    memory_case = Case.model_validate({
        "id": "x-001", "title": "t", "suite": "memory", "source": "human", "requires": ["memory"],
        "turns": [{"user": "一"}, {"user": "二"}, {"user": "三", "new_conversation": True}, {"user": "四"}],
        "expect": {"max_tool_calls": 9}})
    with streaming_client(handler) as http:
        agent()._converse(http, memory_case, "tok")
    assert bodies == [{"message": "一"}, {"message": "二", "conversationId": "1" * 32},
                      {"message": "三"}, {"message": "四", "conversationId": "3" * 32}]


def test_memory_capability_follows_memory_enabled(monkeypatch):
    from app import eval_adapter

    monkeypatch.setenv("EVAL_DB_URL", "postgresql://x")
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", TEST_SERVICE_TOKEN)
    monkeypatch.delenv("MEMORY_ENABLED", raising=False)
    monkeypatch.delenv("RAG_ENABLED", raising=False)
    assert eval_adapter.create().capabilities == set()
    monkeypatch.setenv("MEMORY_ENABLED", "true")
    assert eval_adapter.create().capabilities == {"memory"}


def test_memory_run_deletes_the_conversation_to_wait_for_extraction(monkeypatch):
    from app.eval_adapter import LiveClient

    requests = []

    def handler(request):
        requests.append((request.method, request.url.path))
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, text=sse(("meta", {"conversationId": "c" * 32, "prompt": "system@1"}), done("好")))

    live = agent()
    live.capabilities = {"memory"}
    http = streaming_client(handler)
    monkeypatch.setattr(LiveAgent, "open", lambda self, session: LiveClient(http=http, agent_url="http://agent",
                                                                             token="tok"))
    live.run(case("一"), None)
    assert requests == [("POST", "/v1/chat"), ("DELETE", "/v1/conversations/" + "c" * 32)]


def test_post_state_url_points_at_the_live_database():
    agent = LiveAgent(admin_db_url="", live_db="kurumi_live", agent_url="", kurumi_url="", jwt_secret="",
                      service_token="")
    url = agent.post_state_url(Session("host=db port=5432 user=u dbname=kurumi_eval_abc options='-c search_path=biz'",
                                       "eval_alice"))
    params = conninfo_to_dict(url)
    assert params["dbname"] == "kurumi_live" and params["host"] == "db" and "search_path=biz" in params["options"]
