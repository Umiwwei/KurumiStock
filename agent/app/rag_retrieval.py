"""RAG 检索装配（D5/T7）：按服务配置生成「用户问题 → 帮助文档 + 新闻检索结果」的闭包。

服务启动时**不加载向量模型**（p2-rag-plan §7、D3：启动流程不做迁移/编码），闭包里第一次真正检索时
才创建 ``SentenceTransformerEncoder``（CPU、显式 float32，ADR 0015），之后进程内复用；创建过程用线程锁
串行化，并发首轮请求也只会加载一次模型。

检索语料 = **帮助文档 + 新闻**（p2-rag-plan §4.4、D7/T7）：同一编码器、同一条查询检索指令，分别调
``app.rag.search.search(corpus="help")`` 与 ``search(corpus="news")``，各自用配置里按语料标定的拒答阈值
（``rag_min_score_help`` / ``rag_min_score_news``），两路各取 ``RAG_TOP_K`` 条后按余弦分数降序合并、
按 id 去重，再截断到 ``RAG_TOP_K``。新闻语料为空（还没入库）时新闻一路返回空列表，输出自然只剩帮助文档。

调用方（app/runner.py）用 ``asyncio.to_thread`` 把检索放到工作线程里跑：编码 + 数据库查询都是阻塞的，
直接 await 会卡住事件循环。检索异常向上抛（SearchError / 模型加载失败等），由 runner 捕获后降级为
「本轮没有资料」，不中断对话；这里不吞异常，也不做部分降级（避免两路一半有一半没有的静默状态）。

只读调用 ``app.rag.search.search``（不改 app/rag/ 内部实现）；k 与拒答阈值**显式取自传入的 settings**
（``rag_top_k`` / ``rag_min_score_help`` / ``rag_min_score_news``，与 Agent 服务单一配置源，不依赖
search() 内部再读一遍环境变量）。注意两路各调一次 ``search``，查询文本会被编码两次、各开一次数据库连接；
小语料（75 块帮助 + 新闻）下成本可接受，接入更大语料时再考虑一次编码、两路查询的优化。
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable

from .config import Settings
from .rag.encoder import SentenceTransformerEncoder
from .rag.search import SearchHit, search

# 本轮对话检索的语料（T7：帮助文档 + 新闻，按顺序各检索一路）
CORPORA: tuple[str, ...] = ("help", "news")


def merge_hits(hits: Iterable[SearchHit], *, limit: int) -> list[SearchHit]:
    """多路检索结果 → 按余弦分数降序合并、按 id 去重、取前 ``limit`` 条。

    ``SearchHit.score`` 在纯向量模式（服务默认）下就是余弦相似度；同一 id 在帮助文档与新闻语料里
    不会重名（新闻是 ``news:<id>``），但去重仍按 id 做，避免以后语料重叠时出现重复来源。
    """
    if limit < 1:
        raise ValueError("limit 必须大于 0")
    merged: list[SearchHit] = []
    seen: set[str] = set()
    for hit in sorted(hits, key=lambda item: item.score, reverse=True):
        if hit.id in seen:
            continue
        seen.add(hit.id)
        merged.append(hit)
        if len(merged) >= limit:
            break
    return merged


def build_retriever(settings: Settings) -> Callable[[str], list[SearchHit]]:
    """返回 ``retriever(text) -> list[SearchHit]``；模型延迟到第一次检索时才加载。

    Settings 的校验已经保证 RAG_ENABLED=true 时必有 RAG_DB_URL；这里再兜底一次，避免把 None 传进
    检索层后去读别的环境变量（两个配置源不一致时会静默用错库）。
    """
    if settings.rag_db_url is None:
        raise RuntimeError("RAG_ENABLED=true 时必须配置 RAG_DB_URL（向量库连接串）")
    db_url = settings.rag_db_url.get_secret_value()
    top_k = settings.rag_top_k
    # 每份语料用各自标定的拒答阈值（D4：帮助文档与新闻分开标定，plan §4.4）
    min_scores = {"help": settings.rag_min_score_help, "news": settings.rag_min_score_news}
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
        # help 用 rag_min_score_help、news 用 rag_min_score_news；两路各取 top_k 条，合并后截断到 top_k。
        active_encoder = get_encoder()
        hits: list[SearchHit] = []
        for corpus in CORPORA:
            hits.extend(
                search(
                    text,
                    k=top_k,
                    min_score=min_scores[corpus],
                    encoder=active_encoder,
                    db_url=db_url,
                    corpus=corpus,
                )
            )
        return merge_hits(hits, limit=top_k)

    return retrieve
