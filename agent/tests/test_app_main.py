from fastapi.testclient import TestClient

from app.main import create_app


def test_healthz(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
