"""API 的检索客户端；不导入编码器、torch 或检索数据库。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field

from .config import RagSettings


class RetrievalHit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    body: str
    score: float = Field(allow_inf_nan=False)
    published_at: datetime | None = None
    source: Literal["help", "news"]


@dataclass(frozen=True)
class RetrievalClient:
    url: str
    token: str = field(repr=False)
    top_k: int
    http: httpx.AsyncClient | None = field(default=None, repr=False, compare=False)

    async def __call__(self, text: str) -> list[RetrievalHit]:
        if self.http is not None:
            return await self._search(self.http, text)
        async with httpx.AsyncClient(timeout=8.0, trust_env=False) as http:
            return await self._search(http, text)

    async def _search(self, http: httpx.AsyncClient, text: str) -> list[RetrievalHit]:
        response = await http.post(f"{self.url.rstrip('/')}/v1/search", json={"query": text},
                                   headers={"Authorization": f"Bearer {self.token}"})
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list) or len(data) > self.top_k:
            raise ValueError("检索服务返回的结果数量不合法")
        return [RetrievalHit.model_validate(hit) for hit in data]


def build_retriever(settings: RagSettings, *, http: httpx.AsyncClient | None = None) -> RetrievalClient:
    url, token = settings.retrieval_url, settings.retrieval_service_token
    if not url or token is None or len(token.get_secret_value().encode()) < 32:
        raise ValueError("RAG_ENABLED=true 时 API 需要 RETRIEVAL_URL 和至少 32 字节的 RETRIEVAL_SERVICE_TOKEN")
    parsed = urlparse(url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("RETRIEVAL_URL 必须是无凭据、查询参数和片段的 HTTP(S) 地址")
    if (parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1")
            and os.environ.get("ALLOW_INSECURE_INTERNAL_HTTP", "").lower() not in ("true", "1")):
        raise ValueError("远程检索服务需要 HTTPS，私有容器网络需显式允许内部 HTTP")
    return RetrievalClient(url, token.get_secret_value(), settings.rag_top_k, http)
