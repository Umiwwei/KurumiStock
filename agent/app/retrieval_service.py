"""独立检索进程：uvicorn --factory app.retrieval_service:create_app --port 8100。"""

from __future__ import annotations

import asyncio
import secrets
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .config import RagSettings
from .rag_retrieval import build_retriever


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=2000)


def create_app(settings: RagSettings | None = None) -> FastAPI:
    settings = settings or RagSettings()
    token = settings.retrieval_service_token
    if token is None or len(token.get_secret_value().encode()) < 32:
        raise ValueError("检索服务需要至少 32 字节的 RETRIEVAL_SERVICE_TOKEN")
    expected = token.get_secret_value()
    retrieve = build_retriever(settings)
    # 向量模型只在这个进程首次查询时加载。CPU 并发有界，过载时拒绝排队。
    slots = asyncio.Semaphore(2)
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="retrieval")

    @asynccontextmanager
    async def lifespan(_):
        try:
            yield
        finally:
            await asyncio.to_thread(executor.shutdown, wait=True, cancel_futures=True)

    app = FastAPI(title="Kurumi retrieval", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/search")
    async def search(body: SearchRequest, authorization: Annotated[str | None, Header()] = None) -> list[dict]:
        if authorization is None or not secrets.compare_digest(authorization.encode(), f"Bearer {expected}".encode()):
            raise HTTPException(401, "unauthenticated")
        if slots.locked():
            raise HTTPException(503, "retrieval_busy")
        # 无竞争的 acquire 不挂起；从 locked 到占用名额之间不让出事件循环。
        await slots.acquire()
        try:
            work = asyncio.get_running_loop().run_in_executor(executor, retrieve, body.query)
        except BaseException:
            slots.release()
            raise

        def completed(done):
            # 请求可以取消多次；槽位只随真正的 CPU 工作结束释放。
            slots.release()
            if not done.cancelled():
                done.exception()  # 请求已断开时也取出异常，避免未处理 Future 警告。

        work.add_done_callback(completed)
        hits = await asyncio.shield(work)
        return [{"id": hit.id, "title": hit.title, "body": hit.body, "score": hit.score,
                 "published_at": hit.published_at.isoformat() if hit.published_at else None,
                 "source": "news" if hit.id.startswith("news:") else "help"} for hit in hits]

    return app
