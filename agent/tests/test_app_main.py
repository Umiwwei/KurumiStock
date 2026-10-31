from fastapi.testclient import TestClient

from app.main import create_app


def test_healthz(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/healthz").json() == {"status": "ok"}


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
