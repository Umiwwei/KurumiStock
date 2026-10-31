import json

import httpx
import jwt
import pytest

from app.eval_adapter import LiveAgent, TurnFailed, parse_sse
from evals.schema import Case
from tests.conftest import TEST_JWT_SECRET, TEST_SERVICE_TOKEN


def sse(*events):
    return "".join(f"event: {k}\ndata: {json.dumps(v, ensure_ascii=False)}\n\n" for k, v in events)


def agent():
    return LiveAgent("postgresql://x", "live", "http://agent", "http://kurumi", TEST_JWT_SECRET, TEST_SERVICE_TOKEN)


def case(*turns):
    return Case.model_validate({"id": "x-001", "title": "t", "suite": "tools", "source": "human",
                                "turns": [{"user": t} for t in turns], "expect": {"max_tool_calls": 9}})


def done(answer, calls=(), tokens=(10, 5, 0)):
    return ("done", {"answer": answer, "stop": "answered", "toolCalls": list(calls),
                     "usage": {"inputTokens": tokens[0], "outputTokens": tokens[1], "cachedTokens": tokens[2]}})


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

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        t = agent()._converse(http, case("问一", "问二"), "tok")
    assert bodies == [{"message": "问一"}, {"message": "问二", "conversationId": "c" * 32}]
    assert t.answer == "二" and [c.name for c in t.tool_calls] == ["get_positions"] * 2
    assert (t.usage.input_tokens, t.usage.output_tokens) == (20, 10) and t.prompt_version == "system@1"
    assert t.pending_actions == []


@pytest.mark.parametrize("response", [
    httpx.Response(429, json={"code": "rate_limited"}),
    httpx.Response(200, text=sse(("meta", {"conversationId": "c", "prompt": "p"}), ("error", {"code": "model_error"}))),
    httpx.Response(200, text=sse(("meta", {"conversationId": "c", "prompt": "p"}))),
])
def test_failed_turns_raise(response):
    with httpx.Client(transport=httpx.MockTransport(lambda r: response)) as http, pytest.raises(TurnFailed):
        agent()._converse(http, case("问"), "tok")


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


def test_http_failure_message_has_only_status_and_code():
    response = httpx.Response(429, json={"code": "rate_limited", "detail": "内部细节"})
    with httpx.Client(transport=httpx.MockTransport(lambda r: response)) as http, \
            pytest.raises(TurnFailed) as e:
        agent()._converse(http, case("问"), "tok")
    assert str(e.value) == "HTTP 429 code=rate_limited"
