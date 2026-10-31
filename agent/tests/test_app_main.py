import json

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.main import create_app
from tests.conftest import FakeModel, make_token, reply


def client(settings, *script):
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"items": []}))
    return TestClient(create_app(settings, transport=transport, model=FakeModel(*script)))


def events(response):
    out = []
    for block in response.text.strip().split("\n\n"):
        kind, data = block.split("\n", 1)
        out.append((kind.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return out


def auth(user_id=1001):
    return {"Authorization": f"Bearer {make_token(user_id)}"}


def test_healthz(settings):
    with client(settings) as c:
        assert c.get("/healthz").json() == {"status": "ok"}


def test_chat_streams_sse(settings):
    with client(settings, reply("你好")) as c:
        r = c.post("/v1/chat", json={"message": "  你好  "}, headers=auth())
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    got = events(r)
    assert [k for k, _ in got] == ["meta", "delta", "done"]
    assert got[2][1]["answer"] == "你好"


def test_chat_requires_jwt(settings):
    with client(settings) as c:
        assert c.post("/v1/chat", json={"message": "你好"}).status_code == 401


def test_chat_validates_body(settings):
    with client(settings) as c:
        for body in ({"message": "   "}, {"message": "x" * 2001}, {"message": "hi", "userId": 1002},
                     {"message": "hi", "conversationId": "../x"}):
            assert c.post("/v1/chat", json=body, headers=auth()).status_code == 422, body


def test_conversation_continues_only_for_its_owner(settings):
    with client(settings, reply("一"), reply("二"), reply("三")) as c:
        cid = events(c.post("/v1/chat", json={"message": "第一句"}, headers=auth(1001)))[0][1]["conversationId"]
        c.post("/v1/chat", json={"message": "第二句", "conversationId": cid}, headers=auth(1001))
        c.post("/v1/chat", json={"message": "别人的", "conversationId": cid}, headers=auth(1002))
        model = c.app.state.chat.model
    owner_second, other = model.calls[1][0], model.calls[2][0]
    assert [m["content"] for m in owner_second[1:]] == ["第一句", "一", "第二句"]
    assert [m["content"] for m in other[1:]] == ["别人的"]


def test_delete_conversation(settings):
    with client(settings, reply("一"), reply("二")) as c:
        cid = events(c.post("/v1/chat", json={"message": "第一句"}, headers=auth()))[0][1]["conversationId"]
        assert c.delete(f"/v1/conversations/{cid}", headers=auth()).status_code == 204
        assert c.delete(f"/v1/conversations/{'x' * 300}", headers=auth()).status_code == 422
        c.post("/v1/chat", json={"message": "再来", "conversationId": cid}, headers=auth())
        assert len(c.app.state.chat.model.calls[1][0]) == 2


def test_api_docs_are_not_exposed(settings):
    client = TestClient(create_app(settings))
    assert [client.get(p).status_code for p in ("/docs", "/redoc", "/openapi.json")] == [404] * 3


def test_unauthenticated_body_is_a_top_level_code(settings):
    from typing import Annotated

    from fastapi import Depends

    from app.auth import CurrentUser, current_user

    app = create_app(settings)

    @app.get("/me")
    def me(user: Annotated[CurrentUser, Depends(current_user)]):
        return {}

    client = TestClient(app)  # 不进入 lifespan 也能正确返回 401
    r = client.get("/me")
    assert r.status_code == 401 and r.json() == {"code": "unauthenticated"}
    assert r.headers["WWW-Authenticate"] == "Bearer"


def test_model_is_closed_on_shutdown(settings):
    closed = []

    class Closable(FakeModel):
        async def aclose(self):
            closed.append(True)

    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"items": []}))
    with TestClient(create_app(settings, transport=transport, model=Closable())):
        pass
    assert closed == [True]


def test_empty_model_key_fails_at_startup(settings):
    import pytest

    blank = settings.model_copy(update={"deepseek_api_key": SecretStr("  ")})
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"), TestClient(create_app(blank)):
        pass
