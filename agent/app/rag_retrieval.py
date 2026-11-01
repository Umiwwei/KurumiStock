"""RAG 检索装配（D5）：按服务配置生成「用户问题 → 帮助文档检索结果」的闭包。

服务启动时**不加载向量模型**（p2-rag-plan §7、D3：启动流程不做迁移/编码），闭包里第一次真正检索时
才创建 ``SentenceTransformerEncoder``（CPU、显式 float32，ADR 0015），之后进程内复用；创建过程用线程锁
串行化，并发首轮请求也只会加载一次模型。

调用方（app/runner.py）用 ``asyncio.to_thread`` 把检索放到工作线程里跑：编码 + 数据库查询都是阻塞的，
直接 await 会卡住事件循环。检索异常向上抛（SearchError / 模型加载失败等），由 runner 捕获后降级为
「本轮没有资料」，不中断对话。

只读调用 ``app.rag.search.search``（不改 app/rag/ 内部实现）；k 与拒答阈值**显式取自传入的 settings**
（``rag_top_k`` / ``rag_min_score_help``，与 Agent 服务单一配置源，不依赖 search() 内部再读一遍环境变量），
语料固定为帮助文档 ``help``（新闻语料是 T7，接入时再按 corpus 传 news 阈值）。
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from .config import Settings
from .rag.encoder import SentenceTransformerEncoder
from .rag.search import SearchHit, search

# 本轮对话检索的语料（p2-rag-plan §4.2 的帮助文档；新闻是 T7）
CORPUS = "help"


def build_retriever(settings: Settings) -> Callable[[str], list[SearchHit]]:
    """返回 ``retriever(text) -> list[SearchHit]``；模型延迟到第一次检索时才加载。

    Settings 的校验已经保证 RAG_ENABLED=true 时必有 RAG_DB_URL；这里再兜底一次，避免把 None 传进
    检索层后去读别的环境变量（两个配置源不一致时会静默用错库）。
    """
    if settings.rag_db_url is None:
        raise RuntimeError("RAG_ENABLED=true 时必须配置 RAG_DB_URL（向量库连接串）")
    db_url = settings.rag_db_url.get_secret_value()
    lock = threading.Lock()
    encoder: SentenceTransformerEncoder | None = None

    def get_encoder() -> SentenceTransformerEncoder:
        """第一次调用时加载模型，之后复用；锁内做双重检查，避免并发首轮加载多次。"""
        nonlocal encoder
        with lock:
            if encoder is None:
                encoder = SentenceTransformerEncoder(settings.rag_embedding_model, dim=settings.rag_embedding_dim)
            return encoder

    def retrieve(text: str) -> list[SearchHit]:
        # k / 阈值显式传给检索层：与传入的 settings 保持单一配置源。不传的话 search() 会自己再构造一份
        # RagSettings() 读环境变量，程序化构造 Settings（测试/未来配置中心）时参数会静默不一致。
        # 帮助语料用 rag_min_score_help；新闻（T7）接入时按 corpus 传 rag_min_score_news。
        return search(text, k=settings.rag_top_k, min_score=settings.rag_min_score_help,
                      encoder=get_encoder(), db_url=db_url, corpus=CORPUS)

    return retrieve
