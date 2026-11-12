"""RAG 检索装配（D5/T7）：按服务配置生成「用户问题 → 帮助文档 + 新闻检索结果」的闭包。

服务启动时**不加载向量模型**（p2-rag-plan §7、D3：启动流程不做迁移/编码），闭包里第一次真正检索时
才创建 ``SentenceTransformerEncoder``（CPU、显式 float32，ADR 0015），之后进程内复用；创建过程用线程锁
串行化，并发首轮请求也只会加载一次模型。

检索语料 = **帮助文档 + 新闻**（p2-rag-plan §4.4、D7/T7）：同一编码器、同一条查询检索指令，分别调
``app.rag.search.search(corpus="help")`` 与 ``search(corpus="news")``，各自用配置里按语料标定的拒答阈值
（``rag_min_score_help`` / ``rag_min_score_news``）。**注意 ``search()`` 的 ``corpus`` 参数只负责选默认
拒答阈值，并不过滤语料**：它检索的是同一张 ``rag.chunk`` 表。本装配器显式传 source_prefix，
在 SQL 限定 docs/help/ 或 news:，并再次按块 ID 前缀过滤——
帮助文档路丢弃 ``news:`` 开头的命中，新闻路只保留 ``news:`` 开头的命中。为避免过滤后候选不足，每路检索
``k`` 取 ``RAG_TOP_K`` 的 4 倍（至少 ``RAG_TOP_K``、封顶 ``MAX_TOP_K``），合并（按余弦分数降序、按 id
去重）后截断到 ``RAG_TOP_K``。

新闻时间窗口（上线收口）：``RAG_NEWS_MAX_AGE_DAYS``（默认 30，0 = 不限）> 0 时，新闻一路只保留发布时间在
最近 N 天内的命中（``SearchHit.published_at``，rag 迁移 V2）；没有发布时间的新闻在窗口打开时丢弃。和语料
隔离一样在客户端过滤（overfetch 补偿流失），不改检索 SQL，向量检索的 HNSW 行为与评测口径不变。

配额：合并截断后如果帮助文档一路有命中、但结果里没有任何帮助文档块（新闻分数整体更高），用分数最高的
帮助文档命中替换结果最后一条，保证每轮至少给模型一条帮助文档资料（新闻语料不挤掉平台帮助文档）。

降级：两路各自 try/except——某一路检索失败（数据库/参数/编码异常）只记 warning 并按「这一路没有命中」
继续，另一路照常返回；两路都没有命中时返回空列表（runner 按「本轮没有资料」处理）。模型加载失败发生在
两路之前，不在这里吞掉（由 runner 统一降级）。

调用方（app/runner.py）用 ``asyncio.to_thread`` 把检索放到工作线程里跑：编码 + 数据库查询都是阻塞的，
直接 await 会卡住事件循环。k 与拒答阈值**显式取自传入的 settings**（``rag_top_k`` / ``rag_min_score_help``
/ ``rag_min_score_news``，与 Agent 服务单一配置源，不依赖 search() 内部再读一遍环境变量）。注意两路各调
一次 ``search``，查询文本会被编码两次、各开一次数据库连接；小语料（75 块帮助 + 新闻）下成本可接受，
接入更大语料时再考虑一次编码、两路查询的优化。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta

from .config import MAX_TOP_K, Settings
from .rag.encoder import SentenceTransformerEncoder
from .rag.news import NEWS_SOURCE_PREFIX
from .rag.search import SearchHit, search

log = logging.getLogger(__name__)

# 本轮对话检索的语料（T7：帮助文档 + 新闻，按顺序各检索一路）
CORPORA: tuple[str, ...] = ("help", "news")
# 每路多取 top_k 的几倍候选，补偿「检索后再按 id 前缀过滤」造成的候选流失（封顶 MAX_TOP_K）
OVERFETCH_MULTIPLIER = 4


def overfetch_k(top_k: int) -> int:
    """每路检索深度：top_k 的 ``OVERFETCH_MULTIPLIER`` 倍、至少 top_k、封顶 ``MAX_TOP_K``。"""
    return min(MAX_TOP_K, max(top_k * OVERFETCH_MULTIPLIER, top_k))


def filter_corpus(corpus: str, hits: Iterable[SearchHit]) -> list[SearchHit]:
    """按块 ID 前缀隔离语料：help 丢弃 ``news:``，news 只保留 ``news:``。

    ``search()`` 的 ``corpus`` 只选拒答阈值、不过滤语料，所以两路检索的是同一张表，结果必须在这里过滤，
    否则「新闻一路」实际会召回帮助文档块（阈值也按新闻标定，语义就错了）。
    """
    if corpus == "help":
        return [hit for hit in hits if not hit.id.startswith(NEWS_SOURCE_PREFIX)]
    return [hit for hit in hits if hit.id.startswith(NEWS_SOURCE_PREFIX)]


def within_news_window(hits: Iterable[SearchHit], *, max_age_days: int, now: datetime | None = None) -> list[SearchHit]:
    """新闻时间窗口：只保留发布时间在最近 ``max_age_days`` 天内的命中；0 表示不过滤。

    没有发布时间（``published_at is None``）的命中在窗口打开时丢弃：不知道多旧，不能当「最近的新闻」给模型。
    """
    if max_age_days <= 0:
        return list(hits)
    cutoff = (now or datetime.now(UTC)) - timedelta(days=max_age_days)
    return [hit for hit in hits if hit.published_at is not None and hit.published_at >= cutoff]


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
    depth = overfetch_k(top_k)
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
        active_encoder = get_encoder()
        per_corpus: dict[str, list[SearchHit]] = {}
        for corpus in CORPORA:
            try:
                hits = search(
                    text,
                    k=depth,
                    min_score=min_scores[corpus],
                    encoder=active_encoder,
                    db_url=db_url,
                    corpus=corpus,
                    source_prefix="docs/help/" if corpus == "help" else "news:",
                )
            except Exception as exc:  # noqa: BLE001 — 单路失败只降级这一路，不能影响另一路
                # 只记异常类型，不把异常消息（可能带连接串）写进日志；runner 侧仍会看到成功返回
                log.warning("RAG 检索 %s 语料失败，本轮降级为只用另一路：%s", corpus, type(exc).__name__)
                hits = []
            per_corpus[corpus] = filter_corpus(corpus, hits)
        per_corpus["news"] = within_news_window(per_corpus["news"], max_age_days=settings.rag_news_max_age_days)

        help_hits = per_corpus["help"]
        merged = merge_hits([*help_hits, *per_corpus["news"]], limit=top_k)
        if help_hits and merged:
            help_ids = {hit.id for hit in help_hits}
            if not any(hit.id in help_ids for hit in merged):
                # 配额：新闻分数整体更高时，用最高分帮助文档命中替换最后一条，保证帮助文档不被挤掉
                merged = [*merged[:-1], max(help_hits, key=lambda hit: hit.score)]
        return merged

    return retrieve
