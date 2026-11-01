"""新闻入库：RSS 新闻条目的结构、切块与幂等写入 rag.chunk（docs/agent/p2-rag-plan.md §4.4、§5 T7、D7）。

和帮助文档入库（``app/rag/ingest.py``）的区别：

- 数据来源是 RSS 新闻（``rss_articles``，经 Java 内部只读接口 ``list_recent_news`` 或评测 fixture），
  不是 ``docs/help/*.md``；
- 一条新闻就是一个块：``id = source = news:<article_id>``（``source like 'news:%'`` 是新闻语料的标记），
  ``title`` 是新闻标题，入库文本是「标题 + 摘要」（不抓全文，见 plan §2 非目标）；
- 只入库标题非空**且**有摘要的条目：没有摘要的新闻对检索没有信息量，入库反而污染语料；
- 没有 ``--rebuild``、不做任何 delete：只按 id 幂等 upsert 新闻行，绝不碰帮助文档（``docs/help/%``）的 75 行；
- 编码与写库沿用 T3 的口径：同一编码器显式 float32、batch 编码、按 id ``on conflict do update``，
  编码在事务外先做完（编码失败不碰库），写库失败整体回滚。

CLI 在 ``app/rag/news_ingest.py``（``python -m app.rag.news_ingest --fixture|--api``）。
"""

from __future__ import annotations

import html
import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.rag.encoder import DEFAULT_BATCH_SIZE, EmbeddingEncoder
from app.rag.ingest import IngestError

# 新闻语料在 rag.chunk 里的标记：id 与 source 都是 news:<article_id>（plan §4.4）
NEWS_SOURCE_PREFIX = "news:"

# 编码进度回调：(已完成, 总数)；与 app/rag/ingest.py 同一口径
ProgressCallback = Callable[[int, int], None]

# RSS 的 description/title 常带 HTML 标签（按渲染排版）：script/style 的**内容**要整段去掉，
# 其余标签换成空格再还原实体，避免「<p>贵州茅台</p>」这种文本直接进向量。
_SCRIPT_STYLE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_HTML_TAG = re.compile(r"<[^>]+>")


def strip_html(text: str) -> str:
    """RSS 文本去 HTML：去掉 script/style 内容与所有标签、还原 HTML 实体，并压缩空白。

    真实 RSS 的 description 常是 HTML 片段；只去掉标签不还原实体（``&amp;``/``&#39;``）会让入库文本
    带噪声。只有标签/空白的文本清洗后为空串（``is_ingestable`` 据此跳过）。
    """
    if not text:
        return ""
    cleaned = _SCRIPT_STYLE.sub(" ", text)
    cleaned = _HTML_TAG.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)
    return " ".join(cleaned.split())


class NewsIngestError(IngestError):
    """新闻入库失败（配置/数据/接口问题）。message 直接给用户看，不能带令牌或连接串密码。"""


# 按 id 幂等 upsert：与 app/rag/ingest.py 的 _UPSERT_SQL 同口径。新闻没有 --rebuild，
# 也从不 delete，重跑只更新自己的 news 行，帮助文档行不受影响。
_UPSERT_SQL = """
insert into rag.chunk (id, source, title, body, embedding)
values (%s, %s, %s, %s, %s)
on conflict (id) do update set
    source = excluded.source,
    title = excluded.title,
    body = excluded.body,
    embedding = excluded.embedding,
    updated_at = now()
"""


class NewsItem(BaseModel):
    """一条新闻。fixture（evals/rag/news/corpus.yaml）与 Java 接口 ``list_recent_news`` 都归一成它。

    ``id`` 就是 ``rss_articles.article_id``；``summary`` 允许是空串（``--api`` 时 description 可能为空），
    入库时这类条目不进 rag.chunk（``is_ingestable``）。
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: int = Field(gt=0)
    title: str
    summary: str = ""
    link: str | None = None
    published_at: datetime | None = Field(default=None, alias="publishedAt")


@dataclass(frozen=True)
class NewsChunk:
    """一个新闻块：id = source = ``news:<article_id>``，title 是新闻标题，body 是「标题 + 摘要」。"""

    id: str
    article_id: int
    title: str
    body: str


@dataclass(frozen=True)
class NewsIngestStats:
    """一次新闻入库的数字（CLI 打印与测试断言都用它）。"""

    model_name: str
    dim: int
    model_import_s: float | None
    model_load_s: float | None
    total_items: int    # 数据源里的新闻条数
    ingestable: int     # 标题非空且有摘要、会被入库的条数
    skipped: int        # 缺标题或摘要、被跳过的条数
    encoded: int
    encode_s: float
    inserted: int
    updated: int

    @property
    def written(self) -> int:
        return self.inserted + self.updated

    @property
    def ms_per_chunk(self) -> float:
        return self.encode_s * 1000 / self.encoded if self.encoded else 0.0


def news_chunk_id(article_id: int) -> str:
    """rss_articles.article_id → 块 ID（也是 source）：news:<id>。"""
    if isinstance(article_id, bool) or not isinstance(article_id, int) or article_id < 1:
        raise ValueError(f"article_id 必须是正整数：{article_id!r}")
    return f"{NEWS_SOURCE_PREFIX}{article_id}"


def is_ingestable(item: NewsItem) -> bool:
    """只入库标题非空且有摘要的条目（plan §4.4）；按去 HTML 后的文本判断。

    真实 RSS 只有 ``<p></p>`` 这种空壳摘要，清洗后为空串，同样跳过。
    """
    return bool(strip_html(item.title) and strip_html(item.summary))


def news_body(item: NewsItem) -> str:
    """入库文本：标题 + 摘要（不抓全文），标题/摘要都先去 HTML。"""
    return f"{strip_html(item.title)}\n{strip_html(item.summary)}"


def chunk_news(items: Iterable[NewsItem]) -> list[NewsChunk]:
    """新闻条目 → 新闻块；跳过缺标题/摘要的条目，按 article_id 升序保证输出稳定。

    重复的 article_id 直接报错：同一 id 两个块会让 upsert 互相覆盖，数据源本身有问题。
    """
    chunks: list[NewsChunk] = []
    seen: set[str] = set()
    for item in sorted(items, key=lambda entry: entry.id):
        if not is_ingestable(item):
            continue
        chunk_id = news_chunk_id(item.id)
        if chunk_id in seen:
            raise ValueError(f"新闻 article_id 重复：{item.id}（块 ID {chunk_id}）")
        seen.add(chunk_id)
        chunks.append(
            NewsChunk(id=chunk_id, article_id=item.id, title=strip_html(item.title), body=news_body(item))
        )
    return chunks


def select_ingestable(items: Iterable[NewsItem]) -> list[NewsItem]:
    """标题非空且有摘要的新闻（CLI 预检/统计用；chunk_news 内部用同一判断）。"""
    return [item for item in items if is_ingestable(item)]


def encode_chunks(
    encoder: EmbeddingEncoder,
    chunks: list[NewsChunk],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    on_batch: ProgressCallback | None = None,
) -> list[tuple[NewsChunk, list[float]]]:
    """按 batch_size 分批编码新闻块；每批校验向量条数与维度（与 app/rag/ingest.py 同口径）。"""
    if batch_size < 1:
        raise ValueError("batch_size 必须大于 0")
    pending: list[tuple[NewsChunk, list[float]]] = []
    total = len(chunks)
    for start in range(0, total, batch_size):
        batch = chunks[start : start + batch_size]
        try:
            vectors = encoder.encode([chunk.body for chunk in batch], batch_size=batch_size)
        except RuntimeError as exc:
            first, last = start + 1, start + len(batch)
            raise IngestError(
                f"编码第 {first}–{last} 条新闻失败（第 {start // batch_size + 1} 批，"
                f"batch_size={batch_size}）：{exc}"
            ) from exc
        if len(vectors) != len(batch):
            raise IngestError(f"编码器返回 {len(vectors)} 个向量，本批有 {len(batch)} 条新闻")
        for chunk, vector in zip(batch, vectors, strict=True):
            if len(vector) != encoder.dim:
                raise IngestError(
                    f"新闻块 {chunk.id} 的向量维度是 {len(vector)}，配置的维度是 {encoder.dim}"
                    "（改维度要同步改 rag.chunk.embedding 的列宽）"
                )
            pending.append((chunk, vector))
        if on_batch is not None:
            on_batch(min(start + batch_size, total), total)
    return pending


def check_schema(conn: psycopg.Connection) -> None:
    """建表是独立入口（python -m app.rag.migrate），这里缺表/扩展时给可操作的报错。"""
    if conn.execute("select to_regclass('rag.chunk')").fetchone()[0] is None:
        raise IngestError("向量表 rag.chunk 不存在：先运行 python -m app.rag.migrate 建表")
    if conn.execute("select 1 from pg_extension where extname = 'vector'").fetchone() is None:
        raise IngestError("向量库没有 vector 扩展：先运行 python -m app.rag.migrate 建表（依赖 pgvector）")


def write_news(
    conn: psycopg.Connection,
    pending: list[tuple[NewsChunk, list[float]]],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> tuple[int, int]:
    """在一个事务里按 id 幂等写入新闻块；返回 (新增行数, 更新行数)。

    调用方负责事务边界（psycopg 连接的上下文在成功时提交、异常时回滚）。没有 rebuild/delete：
    新闻行只增改自己，帮助文档（``docs/help/%``）的行不会被删。
    """
    if batch_size < 1:
        raise ValueError("batch_size 必须大于 0")
    inserted = updated = 0
    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        ids = [chunk.id for chunk, _ in batch]
        existing = {row[0] for row in conn.execute("select id from rag.chunk where id = any(%s)", (ids,))}
        rows = [
            (chunk.id, chunk.id, chunk.title, chunk.body, Vector(vector)) for chunk, vector in batch
        ]
        with conn.cursor() as cur:
            cur.executemany(_UPSERT_SQL, rows)
        batch_updated = len(existing & set(ids))
        updated += batch_updated
        inserted += len(ids) - batch_updated
    return inserted, updated


def ingest_news(
    db_url: str,
    *,
    encoder: EmbeddingEncoder,
    items: Sequence[NewsItem] | Iterable[NewsItem],
    batch_size: int = DEFAULT_BATCH_SIZE,
    on_batch: ProgressCallback | None = None,
) -> NewsIngestStats:
    """新闻条目 → 切块 → 编码 → 一个事务里幂等写入 rag.chunk；返回统计（数量与耗时）。

    编码在事务外先做完：编码失败不会碰库；写库失败整体回滚。没有可入库的条目时抛
    ``IngestError``（空语料不能悄悄成功，否则评测会把空库当成通过）。
    """
    all_items = list(items)
    selected = select_ingestable(all_items)
    if not selected:
        raise IngestError("没有可入库的新闻：条目需要同时有非空标题和摘要（--fixture/--api 数据为空？）")
    chunks = chunk_news(selected)

    started = time.perf_counter()
    pending = encode_chunks(encoder, chunks, batch_size=batch_size, on_batch=on_batch)
    encode_s = time.perf_counter() - started

    with psycopg.connect(db_url) as conn:
        check_schema(conn)
        register_vector(conn)
        inserted, updated = write_news(conn, pending, batch_size=batch_size)

    return NewsIngestStats(
        model_name=encoder.model_name,
        dim=encoder.dim,
        model_import_s=getattr(encoder, "import_s", None),
        model_load_s=getattr(encoder, "load_s", None),
        total_items=len(all_items),
        ingestable=len(selected),
        skipped=len(all_items) - len(selected),
        encoded=len(pending),
        encode_s=encode_s,
        inserted=inserted,
        updated=updated,
    )


def item_from_api(raw: Any) -> NewsItem:
    """Java ``list_recent_news`` 的响应条目（app/contract/generated.py 的 NewsFeedItem）→ ``NewsItem``。

    字段名按契约生成物（camelCase）；``summary``/``link``/``publishedAt`` 可能为 null。
    """
    try:
        return NewsItem(
            id=int(raw.articleId),
            title=raw.title or "",
            summary=raw.summary or "",
            link=raw.link,
            published_at=raw.publishedAt,
        )
    except (TypeError, ValueError, ValidationError) as exc:
        # 只报 articleId 的值（Java 数据坏了要能定位），不带任何令牌/请求头。CLI 会打印这条可读错误。
        article_id = getattr(raw, "articleId", None)
        raise NewsIngestError(
            f"Java 接口返回的新闻 articleId={article_id!r} 不合法（必须是正整数）"
        ) from exc
