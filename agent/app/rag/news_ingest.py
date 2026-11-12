"""新闻入库 CLI：RSS 新闻 → 切块 → 编码 → 幂等写入 rag.chunk（docs/agent/p2-rag-plan.md §4.4、§5 T7、D3/D7）。

两种数据来源（二选一）：

    # 评测/本地兜底：读评测 fixture（明确不是真实新闻）
    RAG_DB_URL=... python -m app.rag.news_ingest --fixture evals/rag/news/corpus.yaml

    # 生产：调 Java 内部只读接口 list_recent_news，取 rss_articles 的最新新闻
    KURUMI_API_URL=http://localhost:8080 \\
    AGENT_SERVICE_TOKEN=... KURUMI_USER_JWT=... \\
    RAG_DB_URL=... python -m app.rag.news_ingest --api [--limit 20]

    # 定时任务：只编码有变化的新闻，再清理 30 天前的新闻；用专用账号登录换 JWT（JWT 12 小时过期）
    KURUMI_API_URL=... AGENT_SERVICE_TOKEN=... KURUMI_INGEST_EMAIL=... KURUMI_INGEST_PASSWORD=... \\
    RAG_DB_URL=... python -m app.rag.news_ingest --api --limit 100 --only-changed --prune-older-than-days 30

    # 只清理过期新闻（不取数据、不加载模型）
    RAG_DB_URL=... python -m app.rag.news_ingest --prune-older-than-days 30

约定（与 ``app/rag/news.py`` 一致）：

- 块 ID 与 source 都是 ``news:<article_id>``，一条新闻一块（标题 + 摘要），不抓全文；
- 只入库标题非空且有摘要的条目；没有 ``--rebuild``，只按 id 幂等 upsert 新闻行，
  绝不删除帮助文档（``docs/help/%``）的 75 行，也不碰其它 source 的行；
- 连接串只走环境变量 ``RAG_DB_URL``（与 app/rag/migrate.py、app/rag/ingest.py 一致），
  缺表时提示先运行 ``python -m app.rag.migrate``；
- ``--api`` 的三个环境变量缺失时给可读错误（只报变量名，不打印令牌内容）；
  ``KURUMI_API_URL`` 可能含 ``user:pass@``，终端/日志只打印 ``scheme://host[:port]``（去 userinfo/path）；
- ``--api`` 只取「最近 N 条」（``--limit``，契约上限 100，没有分页/游标）：两次运行之间新增超过 N 条
  新闻会漏。上线口径是**定时任务 + ``--limit 100``**（RSS 每 10 分钟抓一次、两个源，远小于 100 条/轮），
  并且当取到的条数等于 ``--limit`` 且其中**没有一条**是库里已有的，打印「可能漏取」警告（退出码仍是 0，
  定时任务看日志）；真要补齐要扩展接口加游标（改契约，另行立项）；
- 用户 JWT 二选一：``KURUMI_USER_JWT``（手动跑），或 ``KURUMI_INGEST_EMAIL`` + ``KURUMI_INGEST_PASSWORD``
  （定时任务：每次运行先调 Java 的 ``POST /login`` 换一个新 JWT，不用维护会过期的令牌；账号只需要普通
  用户权限，新闻接口不按用户区分数据）；
- ``--prune-older-than-days N`` 删除发布时间早于 N 天前的新闻行（只删 ``news:%`` 且有发布时间的行）。
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import os
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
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
    count_changed,
    count_news,
    ingest_news,
    item_from_api,
    prune_news,
    select_ingestable,
)

# --api 的凭据只从环境变量读：运维提供这三项（RAG_DB_URL 与 migrate/ingest 同一套）
API_URL_ENV = "KURUMI_API_URL"
SERVICE_TOKEN_ENV = "AGENT_SERVICE_TOKEN"
USER_JWT_ENV = "KURUMI_USER_JWT"
# 传输安全（与 MCP 适配器 mcp_server/config.py 同一规则）：KURUMI_API_URL 指向非本机地址时必须 https——
# 服务令牌、用户 JWT、定时任务的登录密码都经它发送；同一私有网络（如 docker compose 内网）里确需明文 http
# 时显式设置 ALLOW_INSECURE_INTERNAL_HTTP=true
ALLOW_INSECURE_ENV = "ALLOW_INSECURE_INTERNAL_HTTP"
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

# 定时任务用：没有 KURUMI_USER_JWT 时用这组账号密码调 POST /login 换 JWT
INGEST_EMAIL_ENV = "KURUMI_INGEST_EMAIL"
INGEST_PASSWORD_ENV = "KURUMI_INGEST_PASSWORD"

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


@dataclass(frozen=True)
class ApiCredentials:
    """--api 的凭据：用户身份二选一——现成的 JWT，或登录用的账号密码（repr 不含密码/令牌）。"""

    api_url: str
    service_token: str = field(repr=False)
    user_jwt: str | None = field(default=None, repr=False)
    login: tuple[str, str] | None = field(default=None, repr=False)


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _is_loopback(host: str) -> bool:
    if host in _LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_transport(api_url: str) -> None:
    """非本机地址必须 https；``ALLOW_INSECURE_INTERNAL_HTTP=true`` 时放行明文 http（只报变量名，不回显 URL）。"""
    parsed = urlparse(api_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise NewsIngestError(f"{API_URL_ENV} 必须是带 host 的 http:// 或 https:// 地址")
    if parsed.scheme == "http" and not _is_loopback(parsed.hostname):
        if _env(ALLOW_INSECURE_ENV).lower() not in ("1", "true", "yes"):
            raise NewsIngestError(
                f"{API_URL_ENV} 指向非本机地址时必须使用 https（服务令牌、用户 JWT 和登录密码都经它发送）；"
                f"同一私有网络里确需明文 http 时显式设置 {ALLOW_INSECURE_ENV}=true"
            )


def api_credentials() -> ApiCredentials:
    """读 --api 需要的环境变量；缺哪个报哪个（只报变量名，不打印值）。

    用户身份：有 ``KURUMI_USER_JWT`` 就用它；否则要同时有 ``KURUMI_INGEST_EMAIL`` 和
    ``KURUMI_INGEST_PASSWORD``（每次运行登录换 JWT）。
    """
    missing = [name for name in (API_URL_ENV, SERVICE_TOKEN_ENV) if not _env(name)]
    user_jwt = _env(USER_JWT_ENV) or None
    email, password = _env(INGEST_EMAIL_ENV), os.environ.get(INGEST_PASSWORD_ENV, "")
    if user_jwt is None and not (email and password):
        missing.append(f"{USER_JWT_ENV}（或 {INGEST_EMAIL_ENV} + {INGEST_PASSWORD_ENV}）")
    if missing:
        raise NewsIngestError(
            f"--api 需要设置环境变量 {', '.join(missing)}："
            f"{API_URL_ENV} 指向 Java 后端，{SERVICE_TOKEN_ENV} 是 Agent 服务令牌，"
            f"{USER_JWT_ENV} 是用户的 JWT（由后端登录接口签发），定时任务可改用 "
            f"{INGEST_EMAIL_ENV}/{INGEST_PASSWORD_ENV} 每次登录换 JWT"
        )
    check_transport(_env(API_URL_ENV))
    return ApiCredentials(
        api_url=_env(API_URL_ENV),
        service_token=_env(SERVICE_TOKEN_ENV),
        user_jwt=user_jwt,
        login=None if user_jwt is not None else (email, password),
    )


async def login_for_jwt(http: httpx.AsyncClient, email: str, password: str) -> str:
    """调 Java 公开的 ``POST /login`` 换用户 JWT（``api_token``）。

    失败只报 HTTP 状态，不回显账号、密码或响应体（响应体可能带令牌）。
    """
    try:
        response = await http.post("/login", json={"email": email, "password": password})
    except httpx.HTTPError as exc:
        raise NewsIngestError(f"登录 Java 后端失败：{type(exc).__name__}") from None
    if response.status_code != 200:
        raise NewsIngestError(
            f"登录 Java 后端失败：HTTP {response.status_code}（检查 {INGEST_EMAIL_ENV}/{INGEST_PASSWORD_ENV}）"
        )
    try:
        token = response.json()["api_token"]
    except (ValueError, KeyError, TypeError):
        token = None
    if not isinstance(token, str) or not token:
        raise NewsIngestError("登录 Java 后端失败：响应里没有 api_token")
    return token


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
        # 401 多半是用户 JWT 过期（12 小时）：定时任务环境里残留了手动验证用的 KURUMI_USER_JWT 时，它优先于
        # 账号密码登录，每轮都会 401，提示怎么改
        hint = (
            f"；用户 JWT 无效或已过期：手动跑时重新登录取 {USER_JWT_ENV}，定时任务不要设 {USER_JWT_ENV}、"
            f"改用 {INGEST_EMAIL_ENV} + {INGEST_PASSWORD_ENV}"
            if exc.status == 401
            else ""
        )
        raise NewsIngestError(
            f"调用 Java 内部接口 list_recent_news 失败：{exc.code}"
            f"（HTTP {exc.status if exc.status is not None else '—'}）{hint}"
        ) from None
    return [item_from_api(raw) for raw in result.data.items]


async def _fetch_via_api(credentials: ApiCredentials, limit: int) -> list[NewsItem]:
    async with httpx.AsyncClient(base_url=credentials.api_url, timeout=30.0) as http:
        user_token = credentials.user_jwt
        if user_token is None:
            if credentials.login is None:
                raise NewsIngestError(
                    f"缺少用户身份：设置 {USER_JWT_ENV}，或 {INGEST_EMAIL_ENV} + {INGEST_PASSWORD_ENV}"
                )
            user_token = await login_for_jwt(http, *credentials.login)
            try:
                response = await http.post("/api/v1/agent/delegations?purpose=mcp",
                                           headers={"Authorization": f"Bearer {user_token}"})
                response.raise_for_status()
                user_token = response.json()["token"]
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                raise NewsIngestError("Java 未能签发新闻入库的只读委托凭据") from None
        return await fetch_recent_news(
            KurumiClient(http, credentials.service_token), user_token=user_token, limit=limit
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
    if stats.unchanged:
        print(f"未变：{stats.unchanged} 条（--only-changed 跳过，未重新编码）")


def possibly_missed(*, fetched: int, limit: int, pre_existing: int, news_before: int) -> bool:
    """--api 是否可能漏取：取满了 limit 条、且其中没有一条是库里已有的（上一轮之后新增的超过了 limit）。

    ``news_before`` 是本轮入库前库里的新闻行数：空库（首次上线、重建库后）第一次跑必然「全是新条目」，
    那是初始状态而不是漏取，不告警。
    """
    return news_before > 0 and fetched >= limit and pre_existing == 0


def prune_cutoff(days: int, *, now: datetime | None = None) -> datetime:
    """--prune-older-than-days 的截止时间（带时区）：发布时间早于它的新闻会被清理、也不再入库。"""
    return (now or datetime.now(UTC)) - timedelta(days=days)


def _prune(db_url: str, days: int) -> int:
    cutoff = prune_cutoff(days)
    try:
        deleted = prune_news(db_url, older_than=cutoff)
    except IngestError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except (psycopg.Error, OSError) as exc:
        print(f"错误：清理过期新闻失败：{_redact(str(exc), db_url)}", file=sys.stderr)
        return 1
    print(f"清理：删除发布时间早于 {days} 天前的新闻 {deleted} 行（只删 {NEWS_SOURCE_PREFIX}* 且有发布时间的行）")
    return 0


def _ingest_stage(args: argparse.Namespace, db_url: str, settings: RagSettings) -> int:
    """取数 → 加载模型 → 入库；返回退出码（0 成功）。清理不在这里做，见 main。"""
    fixture_path: Path | None = args.fixture
    source_label: str
    if args.api:
        try:
            credentials = api_credentials()
        except NewsIngestError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 2
        print(
            f"从 Java 后端取最新新闻（{display_api_url(credentials.api_url)}，limit={args.limit}）…",
            file=sys.stderr,
            flush=True,
        )
        try:
            items = asyncio.run(_fetch_via_api(credentials, args.limit))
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

    # 带 --prune-older-than-days 时，本来就会在这一轮末尾被删掉的旧新闻不入库：否则低产源的旧条目会
    # 每轮「写入 → 删除 → 下一轮当成新条目重新编码」，--only-changed 省下的 CPU 又被吃掉
    too_old = 0
    if args.prune_older_than_days is not None:
        cutoff = prune_cutoff(args.prune_older_than_days)
        kept = [item for item in items if item.published_at is None or item.published_at >= cutoff]
        too_old = len(items) - len(kept)
        items = kept
        if too_old:
            print(
                f"跳过发布时间早于 {args.prune_older_than_days} 天前的新闻 {too_old} 条（会被本轮清理，不入库）",
                file=sys.stderr,
                flush=True,
            )
    selected = select_ingestable(items)
    if not selected and too_old:
        print("取到的新闻都早于清理截止时间，本轮没有要入库的新闻")
        return 0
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

    # 漏取判断要知道入库前库里有没有新闻（空库第一次跑不告警），在写库之前数
    news_before = count_news(db_url) if args.api else 0

    # --only-changed 且一条都没变：不加载模型（定时入库的大多数轮次）
    if args.only_changed and count_changed(db_url, selected) == 0:
        print(f"数据来源：{source_label}")
        print(f"未变：{len(selected)} 条（--only-changed：正文与发布时间都没变，未加载模型、未写库）")
        return 0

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
            only_changed=args.only_changed,
            track_existing=args.api,
        )
    except IngestError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except (psycopg.Error, OSError) as exc:
        print(f"错误：新闻入库失败：{_redact(str(exc), db_url)}", file=sys.stderr)
        return 1
    _print_stats(stats, source_label, args.batch_size)
    if (
        args.api
        and stats.pre_existing is not None
        and possibly_missed(
            fetched=len(items), limit=args.limit, pre_existing=stats.pre_existing, news_before=news_before
        )
    ):
        print(
            f"警告：取到 {len(items)} 条（= --limit）且没有一条是库里已有的新闻，上一轮之后新增的新闻可能超过了"
            f" {args.limit} 条、有遗漏；缩短定时间隔或调大 --limit（上限 {MAX_NEWS_LIMIT}）",
            file=sys.stderr,
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.rag.news_ingest",
        description=(
            "RSS 新闻标题/摘要切块 → 编码 → 幂等写入 rag.chunk"
            "（docs/agent/p2-rag-plan.md §4.4、§5 T7）"
        ),
    )
    # 数据来源可以不给：只给 --prune-older-than-days 时只做清理（不取数据、不加载模型）
    source = parser.add_mutually_exclusive_group()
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
        "--only-changed",
        action="store_true",
        help="跳过正文与发布时间都没变的新闻（不重新编码、不写库），定时入库用",
    )
    parser.add_argument(
        "--prune-older-than-days",
        type=int,
        metavar="N",
        help="入库后（或单独）删除发布时间早于 N 天前的新闻行；只删 news:* 且有发布时间的行",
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
    if args.prune_older_than_days is not None and args.prune_older_than_days < 1:
        parser.error("--prune-older-than-days 必须大于 0")
    if not args.api and args.fixture is None and args.prune_older_than_days is None:
        parser.error("需要 --fixture 或 --api（只清理过期新闻时给 --prune-older-than-days）")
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

    window = settings.rag_news_max_age_days
    if args.prune_older_than_days is not None and 0 < args.prune_older_than_days < window:
        # 清理天数比服务的时间窗口短：窗口里本该能检索到的新闻被提前删了，症状是「只能拿到 N 天」，不报错
        print(
            f"警告：--prune-older-than-days {args.prune_older_than_days} 小于 RAG_NEWS_MAX_AGE_DAYS={window}，"
            f"服务端 {window} 天窗口里较早的新闻会被提前删除；清理天数应不小于窗口天数",
            file=sys.stderr,
        )
    if not args.api and args.fixture is None:
        return _prune(db_url, args.prune_older_than_days)

    # 清理是保底动作：取数/入库失败（后端故障、登录失败、接口返回空）也照常清理过期新闻，
    # 退出码取两步里更差的那个，定时任务仍能看到失败
    code = _ingest_stage(args, db_url, settings)
    if args.prune_older_than_days is not None:
        code = max(code, _prune(db_url, args.prune_older_than_days))
    return code


if __name__ == "__main__":
    sys.exit(main())
