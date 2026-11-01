"""新闻入库 CLI：RSS 新闻 → 切块 → 编码 → 幂等写入 rag.chunk（docs/agent/p2-rag-plan.md §4.4、§5 T7、D3/D7）。

两种数据来源（二选一）：

    # 评测/本地兜底：读评测 fixture（明确不是真实新闻）
    RAG_DB_URL=... python -m app.rag.news_ingest --fixture evals/rag/news/corpus.yaml

    # 生产：调 Java 内部只读接口 list_recent_news，取 rss_articles 的最新新闻
    KURUMI_API_URL=http://localhost:8080 \\
    AGENT_SERVICE_TOKEN=... KURUMI_USER_JWT=... \\
    RAG_DB_URL=... python -m app.rag.news_ingest --api [--limit 20]

约定（与 ``app/rag/news.py`` 一致）：

- 块 ID 与 source 都是 ``news:<article_id>``，一条新闻一块（标题 + 摘要），不抓全文；
- 只入库标题非空且有摘要的条目；没有 ``--rebuild``，只按 id 幂等 upsert 新闻行，
  绝不删除帮助文档（``docs/help/%``）的 75 行，也不碰其它 source 的行；
- 连接串只走环境变量 ``RAG_DB_URL``（与 app/rag/migrate.py、app/rag/ingest.py 一致），
  缺表时提示先运行 ``python -m app.rag.migrate``；
- ``--api`` 的三个环境变量缺失时给可读错误（只报变量名，不打印令牌内容）；
  ``KURUMI_API_URL`` 可能含 ``user:pass@``，终端/日志只打印 ``scheme://host[:port]``（去 userinfo/path）；
- ``--api`` 只取「最近 N 条」（``--limit``，契约上限 100，没有分页/游标）：两次运行之间新增超过 N 条
  新闻会漏，真实上线前需要接口扩展 ``beforeId``/``since`` 游标或定时任务（P2 非目标，已在 PR 风险记录）。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx
import psycopg
from pydantic import ValidationError

from app.config import RagSettings
from app.kurumi.client import KurumiApiError, KurumiClient
from app.rag.encoder import DEFAULT_BATCH_SIZE, SentenceTransformerEncoder
from app.rag.ingest import IngestError
from app.rag.migrate import ConfigError, _redact, default_db_url
from app.rag.news import (
    NEWS_SOURCE_PREFIX,
    NewsIngestError,
    NewsIngestStats,
    NewsItem,
    check_schema,
    ingest_news,
    item_from_api,
    select_ingestable,
)

# --api 的凭据只从环境变量读：运维提供这三项（RAG_DB_URL 与 migrate/ingest 同一套）
API_URL_ENV = "KURUMI_API_URL"
SERVICE_TOKEN_ENV = "AGENT_SERVICE_TOKEN"
USER_JWT_ENV = "KURUMI_USER_JWT"

# 新闻接口的 limit 上限（与 Java 契约 list_recent_news 的 @Min(1) @Max(100) 一致）
MAX_NEWS_LIMIT = 100
DEFAULT_NEWS_LIMIT = 20


def display_api_url(url: str) -> str:
    """日志/终端里只显示 ``scheme://host[:port]``：``KURUMI_API_URL`` 可能含 ``user:pass@``。

    解析失败或没有 scheme/host 时返回占位符（不回显原始值，避免把凭据打进日志）。
    """
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.hostname:
        return "<invalid-url>"
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://{parsed.hostname}{port}"


def api_credentials() -> tuple[str, str, str]:
    """读 --api 需要的三个环境变量；缺哪个报哪个（只报变量名，不打印值）。"""
    values = {name: os.environ.get(name, "") for name in (API_URL_ENV, SERVICE_TOKEN_ENV, USER_JWT_ENV)}
    missing = [name for name, value in values.items() if not value.strip()]
    if missing:
        raise NewsIngestError(
            f"--api 需要设置环境变量 {', '.join(missing)}："
            f"{API_URL_ENV} 指向 Java 后端，{SERVICE_TOKEN_ENV} 是 Agent 服务令牌，"
            f"{USER_JWT_ENV} 是用户的 JWT（由后端登录接口签发）"
        )
    return values[API_URL_ENV].strip(), values[SERVICE_TOKEN_ENV].strip(), values[USER_JWT_ENV].strip()


async def fetch_recent_news(
    client: KurumiClient, *, user_token: str, limit: int = DEFAULT_NEWS_LIMIT
) -> list[NewsItem]:
    """调 Java ``list_recent_news`` 取最新新闻，转换成 ``NewsItem``。

    接口失败（后端不可用、契约不匹配、需要重新登录等）统一转成 ``NewsIngestError``，message 只带
    错误码/状态码，不带请求头里的令牌。
    """
    from app.contract.generated import OPERATIONS

    if not 1 <= limit <= MAX_NEWS_LIMIT:
        raise NewsIngestError(f"limit 必须在 1–{MAX_NEWS_LIMIT} 之间：{limit}")
    args = OPERATIONS["list_recent_news"].args.model_validate({"limit": limit})
    try:
        result = await client.call("list_recent_news", args, user_token)
    except KurumiApiError as exc:
        raise NewsIngestError(
            f"调用 Java 内部接口 list_recent_news 失败：{exc.code}"
            f"（HTTP {exc.status if exc.status is not None else '—'}）"
        ) from None
    return [item_from_api(raw) for raw in result.data.items]


async def _fetch_via_api(api_url: str, service_token: str, user_token: str, limit: int) -> list[NewsItem]:
    async with httpx.AsyncClient(base_url=api_url, timeout=30.0) as http:
        return await fetch_recent_news(
            KurumiClient(http, service_token), user_token=user_token, limit=limit
        )


def load_fixture(path: Path) -> list[NewsItem]:
    """读新闻 fixture 语料（evals/rag/news/corpus.yaml 同格式）。"""
    from evals.rag.news import load_corpus

    try:
        return load_corpus(path)
    except (OSError, ValueError) as exc:
        raise NewsIngestError(f"读取新闻 fixture 失败：{exc}") from exc


def _print_progress(done: int, total: int) -> None:
    print(f"编码 {done}/{total}", file=sys.stderr, flush=True)


def _print_stats(stats: NewsIngestStats, source: str, batch_size: int) -> None:
    timings = []
    if stats.model_import_s is not None:
        timings.append(f"依赖 import {stats.model_import_s:.2f} s")
    if stats.model_load_s is not None:
        timings.append(f"加载 {stats.model_load_s:.2f} s")
    timing_text = f"（{'，'.join(timings)}，float32，CPU）" if timings else ""
    print(f"数据来源：{source}")
    print(f"模型：{stats.model_name}{timing_text}")
    print(
        f"新闻：{stats.total_items} 条，可入库 {stats.ingestable} 条"
        f"（缺标题或摘要跳过 {stats.skipped} 条）"
    )
    print(
        f"编码：{stats.encoded} 块，{stats.encode_s:.2f} s，"
        f"{stats.ms_per_chunk:.1f} ms/块（batch {batch_size}）"
    )
    print(
        f"写入：新增 {stats.inserted} 行，更新 {stats.updated} 行，共 {stats.written} 行"
        f"（source = {NEWS_SOURCE_PREFIX}*）"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.rag.news_ingest",
        description=(
            "RSS 新闻标题/摘要切块 → 编码 → 幂等写入 rag.chunk"
            "（docs/agent/p2-rag-plan.md §4.4、§5 T7）"
        ),
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--fixture",
        type=Path,
        metavar="PATH",
        help="读新闻 fixture 语料（如 evals/rag/news/corpus.yaml），本地/评测兜底",
    )
    source.add_argument(
        "--api",
        action="store_true",
        help=(
            f"调 Java 内部接口 list_recent_news 取最新新闻；需要环境变量 {API_URL_ENV}、"
            f"{SERVICE_TOKEN_ENV}、{USER_JWT_ENV}"
        ),
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_NEWS_LIMIT,
        metavar="N",
        help=f"--api 时最多取几条新闻，默认 {DEFAULT_NEWS_LIMIT}、上限 {MAX_NEWS_LIMIT}（与契约一致）",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        metavar="N",
        help=f"编码与写库每批多少块，默认 {DEFAULT_BATCH_SIZE}",
    )
    parser.add_argument(
        "--model",
        metavar="PATH",
        help="向量模型名或本地模型目录，默认取 RAG_EMBEDDING_MODEL（Qwen/Qwen3-Embedding-0.6B）",
    )
    args = parser.parse_args(argv)
    if args.batch_size < 1:
        parser.error("--batch-size 必须大于 0")
    # --limit 只对 --api 有意义；--fixture 不校验（避免「读 fixture 却被一个无关参数挡下」）
    if args.api and not 1 <= args.limit <= MAX_NEWS_LIMIT:
        parser.error(f"--limit 必须在 1–{MAX_NEWS_LIMIT} 之间")

    # 先校验配置与数据、再加载模型：缺 RAG_DB_URL / 缺表 / 语料为空时不必等模型加载
    try:
        db_url = default_db_url()
    except ConfigError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if not db_url:
        print(
            "错误：没有配置向量库连接串。请设置环境变量 RAG_DB_URL（见 docs/development.md 的 RAG 一节），"
            "并先运行 python -m app.rag.migrate 建表。",
            file=sys.stderr,
        )
        return 2
    try:
        settings = RagSettings()
    except ValidationError as exc:
        print(f"错误：RAG 配置无效：{exc}", file=sys.stderr)
        return 2

    try:
        with psycopg.connect(db_url, connect_timeout=5) as conn:
            check_schema(conn)
    except IngestError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except (psycopg.Error, OSError) as exc:
        print(f"错误：连接向量库失败：{_redact(str(exc), db_url)}", file=sys.stderr)
        return 1

    fixture_path: Path | None = args.fixture
    source_label: str
    if args.api:
        try:
            api_url, service_token, user_jwt = api_credentials()
        except NewsIngestError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 2
        print(
            f"从 Java 后端取最新新闻（{display_api_url(api_url)}，limit={args.limit}）…",
            file=sys.stderr,
            flush=True,
        )
        try:
            items = asyncio.run(
                _fetch_via_api(api_url, service_token, user_jwt, args.limit)
            )
        except NewsIngestError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 1
        source_label = f"Java 内部接口 list_recent_news（rss_articles 最新 {args.limit} 条）"
    else:
        assert fixture_path is not None
        try:
            items = load_fixture(fixture_path)
        except NewsIngestError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 1
        source_label = f"fixture {fixture_path}"

    selected = select_ingestable(items)
    if not selected:
        print(
            "错误：没有可入库的新闻：条目需要同时有非空标题和摘要（--fixture 语料为空？--api 取到 0 条？）",
            file=sys.stderr,
        )
        return 2
    print(
        f"读取 {len(items)} 条新闻，可入库 {len(selected)} 条"
        f"（缺标题或摘要跳过 {len(items) - len(selected)} 条）",
        file=sys.stderr,
        flush=True,
    )

    model_name = args.model or settings.rag_embedding_model
    print(f"加载向量模型 {model_name}（CPU，float32）…", file=sys.stderr, flush=True)
    try:
        encoder = SentenceTransformerEncoder(
            model_name, dim=settings.rag_embedding_dim, batch_size=args.batch_size
        )
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"错误：加载向量模型失败：{exc}", file=sys.stderr)
        return 1

    try:
        stats = ingest_news(
            db_url,
            encoder=encoder,
            items=items,
            batch_size=args.batch_size,
            on_batch=_print_progress,
        )
    except IngestError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except (psycopg.Error, OSError) as exc:
        print(f"错误：新闻入库失败：{_redact(str(exc), db_url)}", file=sys.stderr)
        return 1
    _print_stats(stats, source_label, args.batch_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
