import asyncio
import threading

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.config import RagSettings
from app.rag.search import SearchHit
from app.retrieval_client import build_retriever
from app.retrieval_service import create_app

TOKEN = "private-retrieval-service-token-0123456789"


def settings():
    return RagSettings(RAG_DB_URL="postgresql://localhost/not-connected", RETRIEVAL_URL="http://localhost:8100",
                       RETRIEVAL_SERVICE_TOKEN=TOKEN)


def test_service_checks_identity_and_returns_declared_sources(monkeypatch):
    monkeypatch.setattr("app.retrieval_service.build_retriever", lambda _: lambda query: [
        SearchHit(id="news:1", title="新闻", body="外部文字", score=0.9)])
    with TestClient(create_app(settings())) as client:
        assert client.post("/v1/search", json={"query": "问题"}).status_code == 401
        response = client.post("/v1/search", json={"query": "问题"}, headers={"Authorization": f"Bearer {TOKEN}"})
        assert response.status_code == 200 and response.json()[0]["source"] == "news"
        assert client.post("/v1/search", json={"query": "x" * 2001},
                           headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 422


@pytest.mark.anyio
async def test_api_client_uses_only_its_service_token():
    retriever = build_retriever(settings())
    with respx.mock:
        route = respx.post("http://localhost:8100/v1/search").mock(return_value=httpx.Response(200, json=[
            {"id": "help:1", "title": "帮助", "body": "正文", "score": 0.8,
             "published_at": None, "source": "help"}]))
        hits = await retriever("问题")
        assert hits[0].source == "help"
        assert route.calls[0].request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert TOKEN not in repr(retriever)


def test_api_requires_separate_retrieval_credentials():
    with pytest.raises(ValueError, match="RETRIEVAL_URL"):
        build_retriever(RagSettings())


@pytest.mark.anyio
async def test_invalid_remote_payload_is_rejected():
    with respx.mock:
        respx.post("http://localhost:8100/v1/search").mock(return_value=httpx.Response(200, json={"oops": []}))
        with pytest.raises(ValueError, match="结果数量"):
            await build_retriever(settings())("问题")


@pytest.mark.anyio
async def test_cancelled_requests_keep_slots_until_cpu_work_finishes(monkeypatch):
    release = threading.Event()
    entered = []

    def retrieve(query):
        entered.append(query)
        assert release.wait(5)
        return []

    monkeypatch.setattr("app.retrieval_service.build_retriever", lambda _: retrieve)
    app = create_app(settings())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://retrieval.test") as http:
            async def search(query):
                return await http.post("/v1/search", json={"query": query},
                                       headers={"Authorization": f"Bearer {TOKEN}"})

            requests = [asyncio.create_task(search(str(i))) for i in range(2)]
            try:
                async with asyncio.timeout(2):
                    while len(entered) != 2:
                        await asyncio.sleep(0.001)
                for request in requests:
                    request.cancel()
                await asyncio.gather(*requests, return_exceptions=True)
                assert (await search("overloaded")).status_code == 503
                assert len(entered) == 2
            finally:
                release.set()
                await asyncio.gather(*requests, return_exceptions=True)
