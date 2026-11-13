"""请求关联：Trace ID 从请求头传到日志和对 Java 的调用；不合法的请求头不会被沿用。"""

from __future__ import annotations

import json
import logging
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.logs import configure_logging
from app.main import create_app
from app.trace_context import current_trace_id, current_traceparent, from_traceparent
from tests.conftest import FakeModel, GrantJava, make_token, reply

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
INCOMING = f"00-{TRACE_ID}-00f067aa0ba902b7-01"


def auth():
    return {"Authorization": f"Bearer {make_token(1001)}"}


class RecordingJava:
    def __init__(self):
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json={"items": []})


def trace_id_of(request: httpx.Request) -> str:
    return request.headers["traceparent"].split("-")[1]


@pytest.mark.parametrize("value", [
    None,
    "",
    "garbage",
    INCOMING.upper(),
    f"01-{TRACE_ID}-00f067aa0ba902b7-01",  # 只认版本 00
    f"00-{'0' * 32}-00f067aa0ba902b7-01",
    f"00-{TRACE_ID}-{'0' * 16}-01",
    f"00-{TRACE_ID}-00f067aa0ba902b7-01-extra",
    INCOMING + "\n{\"level\":\"ERROR\"}",  # 不能借这个头往日志里注入内容
])
def test_invalid_traceparent_gets_a_new_trace_id(value):
    context = from_traceparent(value)
    assert context.trace_id != TRACE_ID
    assert len(context.trace_id) == 32 and len(context.parent_id) == 16


def test_valid_traceparent_keeps_trace_id_but_not_parent_id():
    context = from_traceparent(INCOMING)
    assert context.trace_id == TRACE_ID
    assert context.parent_id != "00f067aa0ba902b7"
    assert context.traceparent == f"00-{TRACE_ID}-{context.parent_id}-01"


def test_chat_passes_trace_id_to_response_and_tool_calls(settings):
    java = RecordingJava()
    model = FakeModel(reply("", ("get_positions", {})), reply("好"))
    with TestClient(create_app(settings, transport=httpx.MockTransport(java), model=model)) as c:
        response = c.post("/v1/chat", json={"message": "hi"}, headers={**auth(), "traceparent": INCOMING})
    assert response.status_code == 200
    assert response.headers["X-Trace-Id"] == TRACE_ID
    assert '"type": "done"' in response.text or "event: done" in response.text
    assert java.requests, "工具调用应该请求 Java"
    assert all(trace_id_of(r) == TRACE_ID for r in java.requests)
    # 发给 Java 的 parent-id 是 Agent 自己的
    assert all(r.headers["traceparent"] != INCOMING for r in java.requests)


def test_invalid_header_is_replaced_and_not_forwarded(settings):
    java = RecordingJava()
    model = FakeModel(reply("", ("get_positions", {})), reply("好"))
    bad = "00-not-a-trace-id-01"
    with TestClient(create_app(settings, transport=httpx.MockTransport(java), model=model)) as c:
        response = c.post("/v1/chat", json={"message": "hi"}, headers={**auth(), "traceparent": bad})
    assert len(response.headers["X-Trace-Id"]) == 32
    assert all(trace_id_of(r) == response.headers["X-Trace-Id"] for r in java.requests)


def test_each_request_without_header_gets_its_own_trace_id(settings):
    with TestClient(create_app(settings, transport=httpx.MockTransport(RecordingJava()), model=FakeModel())) as c:
        first = c.get("/healthz").headers["X-Trace-Id"]
        second = c.get("/healthz").headers["X-Trace-Id"]
    assert first != second
    assert current_trace_id() is None


def test_error_responses_also_carry_trace_id(settings):
    with TestClient(create_app(settings, transport=httpx.MockTransport(RecordingJava()), model=FakeModel())) as c:
        response = c.post("/v1/chat", json={"message": "hi"}, headers={"traceparent": INCOMING})
    assert response.status_code == 401
    assert response.headers["X-Trace-Id"] == TRACE_ID


def test_browser_can_read_trace_id_across_origins(settings):
    with TestClient(create_app(settings, transport=httpx.MockTransport(RecordingJava()), model=FakeModel())) as c:
        response = c.get("/healthz", headers={"Origin": "http://localhost:5173"})
    assert "x-trace-id" in response.headers["access-control-expose-headers"].lower()


def test_background_task_worker_keeps_trace_id(settings):
    java = RecordingJava()
    model = FakeModel(reply("", ("get_positions", {})), reply("好"))
    task_settings = settings.model_copy(update={"tasks_enabled": True})
    with TestClient(create_app(task_settings, transport=httpx.MockTransport(GrantJava(java)), model=model)) as c:
        created = c.post("/v1/tasks", json={"message": "hi"}, headers={**auth(), "traceparent": INCOMING})
        assert created.status_code in (200, 201, 202), created.text
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status = c.get(f"/v1/tasks/{created.json()['taskId']}", headers=auth()).json()["status"]
            if status == "completed":
                break
            time.sleep(0.02)
    assert status == "completed"
    assert java.requests and all(trace_id_of(r) == TRACE_ID for r in java.requests)


@pytest.fixture
def clean_logging():
    """configure_logging 改的是全局状态，测完还原。"""
    names = ("", "app", "httpx", "uvicorn", "uvicorn.error", "uvicorn.access")
    saved = {n: (logging.getLogger(n), list(logging.getLogger(n).handlers), logging.getLogger(n).level,
                 logging.getLogger(n).propagate) for n in names}
    yield
    for logger, handlers, level, propagate in saved.values():
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate


def test_json_logs_carry_trace_id_and_escape_message(settings, clean_logging, capsys):
    configure_logging("json", "INFO")
    with TestClient(create_app(settings, transport=httpx.MockTransport(RecordingJava()), model=FakeModel())) as c:
        marker = logging.getLogger("app.test_marker")

        @c.app.get("/_log")
        async def write_log() -> dict[str, str]:
            marker.info('第一行\n{"level":"ERROR"}')
            return {"traceparent": current_traceparent() or ""}

        response = c.get("/_log", headers={"traceparent": INCOMING})
    assert response.json()["traceparent"].split("-")[1] == TRACE_ID

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    entry = next(e for e in lines if e["logger"] == "app.test_marker")
    assert entry["trace_id"] == TRACE_ID
    assert entry["level"] == "INFO" and entry["service"] == "agent"
    # 消息里的换行不会变成新的一条日志
    assert entry["message"] == '第一行\n{"level":"ERROR"}'


def test_logs_outside_a_request_have_no_trace_id(clean_logging, capsys):
    configure_logging("json", "INFO")
    logging.getLogger("app.test_marker").info("启动")
    entry = json.loads(capsys.readouterr().out.strip())
    assert "trace_id" not in entry


def test_json_logs_include_exception(clean_logging, capsys):
    configure_logging("json", "INFO")
    try:
        raise ValueError("boom")
    except ValueError:
        logging.getLogger("app.test_marker").warning("失败", exc_info=True)
    entry = json.loads(capsys.readouterr().out.strip())
    assert "ValueError" in entry["exception"]


def test_text_format_shows_trace_id_placeholder(clean_logging, capsys):
    configure_logging("text", "INFO")
    logging.getLogger("app.test_marker").info("启动")
    assert "[-] 启动" in capsys.readouterr().out


def test_third_party_info_logs_stay_off(clean_logging, capsys):
    # httpx 的 INFO 日志带完整 URL 和查询参数，不能输出
    configure_logging("json", "DEBUG")
    logging.getLogger("httpx").info("HTTP Request: GET http://backend:8080/x?stock=600519")
    logging.getLogger("app.test_marker").debug("自己的日志")
    out = capsys.readouterr().out
    assert "600519" not in out
    assert "自己的日志" in out


def test_configure_logging_replaces_its_own_handler(clean_logging, capsys):
    configure_logging("json", "INFO")
    configure_logging("json", "INFO")
    logging.getLogger("app.test_marker").info("一条")
    assert len(capsys.readouterr().out.strip().splitlines()) == 1


def test_uvicorn_logs_go_through_root(clean_logging, capsys):
    uvicorn_logger = logging.getLogger("uvicorn.access")
    uvicorn_logger.addHandler(logging.NullHandler())
    uvicorn_logger.propagate = False
    configure_logging("json", "INFO")
    uvicorn_logger.info("GET /healthz 200")
    entry = json.loads(capsys.readouterr().out.strip())
    assert entry["logger"] == "uvicorn.access"


def test_logging_is_configured_only_on_real_startup(settings, monkeypatch):
    calls = []
    monkeypatch.setattr("app.main.configure_logging", lambda *args: calls.append(args))
    from pydantic import SecretStr

    monkeypatch.setattr("app.main.get_settings", lambda: settings.model_copy(
        update={"log_format": "json", "agent_db_url": SecretStr("postgresql://not-opened")}))
    create_app(settings)
    assert calls == []
    create_app()
    assert calls == [("json", "INFO")]

def test_access_log_drops_query_string(clean_logging, capsys):
    configure_logging("json", "INFO")
    # 参数顺序和 uvicorn 的 access_logger.info 一致
    logging.getLogger("uvicorn.access").info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET",
                                             "/v1/tasks/t1/events?after=3&secret=abc123", "1.1", 200)
    entry = json.loads(capsys.readouterr().out.strip())
    assert "abc123" not in entry["message"]
    assert '"GET /v1/tasks/t1/events HTTP/1.1" 200' in entry["message"]


def _raising_client(settings):
    c = TestClient(create_app(settings, transport=httpx.MockTransport(RecordingJava()), model=FakeModel()),
                   raise_server_exceptions=False)

    @c.app.get("/_boom")
    async def boom() -> None:
        raise RuntimeError("内部细节")

    return c


def test_unhandled_exception_response_carries_trace_id(settings):
    with _raising_client(settings) as c:
        response = c.get("/_boom", headers={"traceparent": INCOMING})
    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    assert response.headers["X-Trace-Id"] == TRACE_ID


def test_unhandled_exception_is_logged_with_trace_id(settings, clean_logging, capsys):
    configure_logging("json", "INFO")
    with _raising_client(settings) as c:
        c.get("/_boom", headers={"traceparent": INCOMING})
    entries = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    entry = next(e for e in entries if e["logger"] == "app.trace_context")
    assert entry["trace_id"] == TRACE_ID
    assert "RuntimeError" in entry["message"]
    # 和仓库其他地方一样只记异常类型，异常内容不进这条日志
    assert "内部细节" not in entry["message"]


def test_exception_after_response_started_keeps_the_stream(settings):
    from fastapi.responses import StreamingResponse

    with _raising_client(settings) as c:
        @c.app.get("/_boom_stream")
        async def boom_stream() -> StreamingResponse:
            async def body():
                yield b"first"
                raise RuntimeError("中途失败")

            return StreamingResponse(body())

        response = c.get("/_boom_stream", headers={"traceparent": INCOMING})
    assert response.status_code == 200
    assert response.headers["X-Trace-Id"] == TRACE_ID
    assert response.text == "first"
