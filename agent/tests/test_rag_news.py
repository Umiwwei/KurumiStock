"""新闻进 RAG（P2 T7）：fixture 语料/切块/幂等入库、--api 取数、qrels lint、新闻评测报告与阈值。

不依赖模型下载：入库与 --api 取数都用 fake（FakeEncoder / FakeKurumiClient）；数据库用例需要真实
PostgreSQL + pgvector，没有 EVAL_DB_URL 时跳过（沿用 conftest 的 eval_db 口径）。为了不在共享库里留数据，
测试模块在同一个实例里建临时库，用例之间清空 rag.chunk，模块结束时删库（与 test_rag_ingest.py 同一套写法）。
"""

from __future__ import annotations

import hashlib
import math
import random
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import psycopg
import pytest
from pgvector.psycopg import register_vector
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.config import RagSettings
from app.kurumi.client import KurumiApiError
from app.rag.migrate import migrate
from app.rag.news import (
    NEWS_SOURCE_PREFIX,
    NewsChunk,
    NewsIngestError,
    NewsItem,
    chunk_news,
    encode_chunks,
    ingest_news,
    is_ingestable,
    item_from_api,
    news_body,
    news_chunk_id,
    prune_news,
    select_ingestable,
    strip_html,
    write_news,
)
from app.rag.news_ingest import (
    api_credentials,
    display_api_url,
    fetch_recent_news,
    login_for_jwt,
    possibly_missed,
)
from app.rag.news_ingest import (
    main as news_ingest_main,
)
from app.rag.search import SearchHit
from app.rag_retrieval import build_retriever
from evals.rag import (
    BASELINE_NEWS_CHUNKS,
    GATE_RECALL_AT_5,
    ScoredQuery,
    build_report,
    evaluate_split,
    metrics_table,
    render_markdown,
    report_to_json,
)
from evals.rag.__main__ import collect, news_chunk_ids
from evals.rag.news import (
    CORPUS_FILE,
    MIN_NEWS_QUERIES,
    NewsQuery,
    lint,
    load_corpus,
    load_queries,
)
from tests.conftest import TEST_JWT_SECRET, TEST_SERVICE_TOKEN

AGENT_DIR = Path(__file__).resolve().parents[1]

# 清掉外部 RAG_* 环境变量，避免开发者 shell 的配置干扰测试（与 test_rag_ingest.py 同一套）
RAG_ENV_VARS = (
    "RAG_ENABLED",
    "RAG_DB_URL",
    "RAG_TOP_K",
    "RAG_MIN_SCORE_HELP",
    "RAG_MIN_SCORE_NEWS",
    "RAG_NEWS_MAX_AGE_DAYS",
    "RAG_EMBEDDING_MODEL",
    "RAG_EMBEDDING_DIM",
)
# --api 的三个环境变量
API_ENV_VARS = (
    "KURUMI_API_URL", "AGENT_SERVICE_TOKEN", "KURUMI_USER_JWT", "KURUMI_INGEST_EMAIL", "KURUMI_INGEST_PASSWORD",
    "ALLOW_INSECURE_INTERNAL_HTTP",
)
# vector(1024) 列要求正好 1024 维，造一行合法数据用
ZERO_VECTOR_1024 = "[" + ",".join(["0"] * 1024) + "]"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (*RAG_ENV_VARS, *API_ENV_VARS):
        monkeypatch.delenv(name, raising=False)


class FakeEncoder:
    """确定性假编码器：同一文本永远得到同一个归一化向量（与 test_rag_ingest.py 同口径）。"""

    model_name = "fake-encoder"
    load_s = None

    def __init__(self, dim: int = 1024):
        self.dim = dim
        self.calls: list[list[str]] = []

    def encode(self, texts: Sequence[str], *, batch_size: int | None = None) -> list[list[float]]:
        batch = list(texts)
        self.calls.append(batch)
        return [self._vector(text) for text in batch]

    def _vector(self, text: str) -> list[float]:
        seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")
        rng = random.Random(seed)
        values = [rng.uniform(-1.0, 1.0) for _ in range(self.dim)]
        norm = math.sqrt(sum(value * value for value in values)) or 1.0
        return [value / norm for value in values]


def _expected_batch_sizes(total: int, batch_size: int) -> list[int]:
    sizes = [batch_size] * (total // batch_size)
    if total % batch_size:
        sizes.append(total % batch_size)
    return sizes


def _news_item(article_id: int, *, title: str | None = None, summary: str | None = None) -> NewsItem:
    return NewsItem(
        id=article_id,
        title=f"新闻标题 {article_id}" if title is None else title,
        summary=f"新闻摘要 {article_id}" if summary is None else summary,
        link=f"https://example.com/{article_id}",
    )


def _nq(
    qid: str,
    text: str,
    relevant: Sequence[str] = (),
    tags: Sequence[str] = ("direct",),
    split: str = "dev",
    note: str | None = None,
) -> NewsQuery:
    return NewsQuery(
        id=qid, query=text, relevant=list(relevant), tags=list(tags), split=split, note=note
    )


class FakeKurumiClient:
    """假 KurumiClient：记录调用参数，返回固定响应或抛错。"""

    def __init__(self, *, items: Sequence[SimpleNamespace] | None = None, error: Exception | None = None):
        self.items = list(items or [])
        self.error = error
        self.calls: list[tuple[str, object, str]] = []

    async def call(self, name, args, user_token):
        self.calls.append((name, args, user_token))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(data=SimpleNamespace(items=self.items))


# ---- 数据库夹具：临时库 + 用例间清空（与 test_rag_ingest.py / test_rag_search.py 同一套） ----


def _create_temp_database(admin_url: str) -> tuple[str, str]:
    name = f"kurumi_rag_news_{uuid.uuid4().hex[:10]}"
    try:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
    except psycopg.errors.InsufficientPrivilege:
        pytest.skip("EVAL_DB_URL 的账号没有 CREATEDB 权限，跳过新闻入库的数据库用例")
    params = conninfo_to_dict(admin_url)
    params["dbname"] = name
    params.pop("options", None)
    return name, make_conninfo(**params)


def _drop_temp_database(admin_url: str, name: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(name)))


@pytest.fixture(scope="module")
def rag_db_url(eval_db) -> Iterator[str]:
    """在 EVAL_DB_URL 的实例里建一个临时库并应用 RAG 迁移，模块结束删库。"""
    name, url = _create_temp_database(eval_db.admin_url)
    try:
        try:
            migrate(url)
        except (psycopg.errors.InsufficientPrivilege, psycopg.errors.UndefinedFile):
            pytest.skip("临时库建不了 vector 扩展（需要 CREATE EXTENSION 权限或 pgvector 已装）")
        yield url
    finally:
        _drop_temp_database(eval_db.admin_url, name)


@pytest.fixture
def clean_chunks(rag_db_url) -> Iterator[None]:
    """每个用例开始/结束都清空 rag.chunk：用例之间互不影响（临时库只有本模块在用）。"""

    def _clear() -> None:
        with psycopg.connect(rag_db_url) as conn:
            conn.execute("delete from rag.chunk")

    _clear()
    yield
    _clear()


# ---- 语料与切块：不需要数据库 ----


def test_news_corpus_fixture_is_consistent():
    """fixture 语料必须与基线条数一致，且全部可入库（缺摘要的条目会入库时被跳过、评测覆盖不到）。"""
    corpus = load_corpus()
    assert len(corpus) == BASELINE_NEWS_CHUNKS == 24
    assert len({item.id for item in corpus}) == len(corpus)
    assert all(is_ingestable(item) for item in corpus)
    assert all(item.title.strip() and item.summary.strip() for item in corpus)
    assert all(item.link and item.link.startswith("https://example.com/") for item in corpus)
    # 时间字段要能解析（评测的时间相关问题与 fixture 排序都依赖它）
    assert all(item.published_at is not None for item in corpus)
    # fixture 明确是评测数据，不是真实新闻：文件头要写清楚
    assert "评测 fixture" in CORPUS_FILE.read_text(encoding="utf-8")


def test_chunk_news_builds_one_chunk_per_news_item():
    corpus = load_corpus()
    chunks = chunk_news(corpus)
    assert len(chunks) == len(corpus) == BASELINE_NEWS_CHUNKS
    # 按 article_id 升序，id 与 source 都是 news:<id>
    assert [chunk.article_id for chunk in chunks] == sorted(item.id for item in corpus)
    for chunk, item in zip(chunks, sorted(corpus, key=lambda entry: entry.id), strict=True):
        assert isinstance(chunk, NewsChunk)
        assert chunk.id == news_chunk_id(item.id) == f"{NEWS_SOURCE_PREFIX}{item.id}"
        assert chunk.title == item.title.strip()
        assert chunk.body == news_body(item) == f"{item.title.strip()}\n{item.summary.strip()}"
        # 标题和摘要都在入库文本里（检索要能命中两者）
        assert item.summary.strip()[:12] in chunk.body


def test_chunk_news_skips_items_without_title_or_summary_and_raises_on_duplicates():
    items = [
        _news_item(3),
        _news_item(1, title=""),
        _news_item(2, summary="   "),
        _news_item(4),
    ]
    chunks = chunk_news(items)
    assert [chunk.id for chunk in chunks] == ["news:3", "news:4"]
    assert [item.id for item in select_ingestable(items)] == [3, 4]
    with pytest.raises(ValueError, match="article_id 重复"):
        chunk_news([_news_item(5), _news_item(5)])


@pytest.mark.parametrize("bad", [0, -1, True, "1"])
def test_news_chunk_id_rejects_bad_article_ids(bad):
    with pytest.raises(ValueError, match="article_id"):
        news_chunk_id(bad)


def test_news_item_rejects_extra_fields():
    """fixture 字段拼错不能让 NewsItem 静默忽略（否则切块少了摘要就悄悄失败）。"""
    with pytest.raises(ValueError):
        NewsItem.model_validate({"id": 1, "title": "标题", "summary": "摘要", "publisheAt": "2026-10-30 09:00"})


def test_encode_news_batches_and_validates_dimension():
    chunks = chunk_news([_news_item(index) for index in range(1, 25)])
    encoder = FakeEncoder()
    pending = encode_chunks(encoder, chunks, batch_size=10)
    assert [len(batch) for batch in encoder.calls] == _expected_batch_sizes(len(chunks), 10)
    assert len(pending) == len(chunks)
    assert all(len(vector) == 1024 for _, vector in pending)
    assert encoder.calls[0][0] == chunks[0].body  # 编码的是「标题 + 摘要」

    class ShortVectorEncoder(FakeEncoder):
        def encode(self, texts: Sequence[str], *, batch_size: int | None = None) -> list[list[float]]:
            return [[0.0] * 8 for _ in texts]

    with pytest.raises(Exception, match="维度"):
        encode_chunks(ShortVectorEncoder(), chunks, batch_size=10)


# ---- --api 取数：不需要数据库 ----


def test_item_from_api_converts_contract_fields():
    raw = SimpleNamespace(
        articleId=42, title="标题", summary=None, link=None, publishedAt="2026-10-31T18:00:00"
    )
    item = item_from_api(raw)
    assert item.id == 42 and item.title == "标题" and item.summary == ""
    assert item.link is None and item.published_at is not None


def test_item_from_api_carries_published_at_from_contract_model():
    """--api 的发布时间映射：契约生成物 NewsFeedItem.publishedAt（北京时间、无时区）→ 带时区的 published_at。"""
    from app.contract.generated import NewsFeedItem

    raw = NewsFeedItem.model_validate(
        {"articleId": 7, "title": "标题", "summary": "摘要", "publishedAt": "2026-10-31T15:40:00"}
    )
    item = item_from_api(raw)
    assert item.published_at == datetime(2026, 10, 31, 15, 40, tzinfo=ZoneInfo("Asia/Shanghai"))
    assert chunk_news([item])[0].published_at == item.published_at
    undated = item_from_api(NewsFeedItem.model_validate({"articleId": 8, "title": "标题", "publishedAt": None}))
    assert undated.published_at is None


@pytest.mark.anyio
async def test_fetch_recent_news_calls_contract_operation_and_filters_nothing():
    items = [
        SimpleNamespace(articleId=1, title="标题一", summary="摘要一", link=None, publishedAt=None),
        SimpleNamespace(articleId=2, title="标题二", summary=None, link=None, publishedAt=None),
    ]
    client = FakeKurumiClient(items=items)
    result = await fetch_recent_news(client, user_token="user-jwt", limit=7)
    assert [item.id for item in result] == [1, 2]
    name, args, token = client.calls[0]
    assert name == "list_recent_news" and token == "user-jwt"
    assert args.model_dump(exclude_none=True) == {"limit": 7}
    # 摘要为空的条目保留在 NewsItem 里，由 select_ingestable 在入库前跳过
    assert not is_ingestable(result[1])


@pytest.mark.anyio
async def test_fetch_recent_news_wraps_api_error_without_tokens():
    client = FakeKurumiClient(error=KurumiApiError("backend_unavailable", 503, detail="secret-token"))
    with pytest.raises(Exception, match="backend_unavailable") as excinfo:
        await fetch_recent_news(client, user_token="user-jwt", limit=5)
    assert "secret-token" not in str(excinfo.value)
    assert "user-jwt" not in str(excinfo.value)


@pytest.mark.anyio
async def test_fetch_recent_news_401_hints_stale_jwt():
    client = FakeKurumiClient(error=KurumiApiError("unauthorized", 401))
    with pytest.raises(NewsIngestError, match="HTTP 401") as excinfo:
        await fetch_recent_news(client, user_token="user-jwt", limit=5)
    message = str(excinfo.value)
    assert "已过期" in message and "KURUMI_INGEST_EMAIL" in message
    assert "user-jwt" not in message
    # 别的错误不带这段提示
    client = FakeKurumiClient(error=KurumiApiError("backend_unavailable", 503))
    with pytest.raises(NewsIngestError) as excinfo:
        await fetch_recent_news(client, user_token="user-jwt", limit=5)
    assert "已过期" not in str(excinfo.value)


def test_api_credentials_reports_missing_variable_names_only(monkeypatch):
    monkeypatch.setenv("KURUMI_API_URL", "http://127.0.0.1:8080")
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "super-secret-service-token-value")
    with pytest.raises(Exception, match="KURUMI_USER_JWT") as excinfo:
        api_credentials()
    message = str(excinfo.value)
    assert "super-secret-service-token-value" not in message
    assert "AGENT_SERVICE_TOKEN" in message


# ---- 入库：需要临时库 ----


def test_ingest_news_writes_news_rows_and_keeps_help_rows(rag_db_url, clean_chunks):
    """新闻入库只 upsert news:<id> 行：先放一行帮助文档哨兵，断言它没被删/改。"""
    with psycopg.connect(rag_db_url) as conn:
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values "
            "(%s, %s, %s, %s, %s::vector)",
            ("account#what-is-kurumistock", "docs/help/account.md", "帮助文档 > 简介", "帮助正文", ZERO_VECTOR_1024),
        )
    corpus = load_corpus()
    encoder = FakeEncoder()
    stats = ingest_news(rag_db_url, encoder=encoder, items=corpus, batch_size=10)
    assert (stats.total_items, stats.ingestable, stats.skipped) == (len(corpus), len(corpus), 0)
    assert (stats.inserted, stats.updated) == (len(corpus), 0)
    assert [len(batch) for batch in encoder.calls] == _expected_batch_sizes(len(corpus), 10)

    with psycopg.connect(rag_db_url) as conn:
        news_rows = conn.execute(
            "select id, source, title, body, vector_dims(embedding) from rag.chunk "
            "where source like 'news:%' order by id"
        ).fetchall()
        help_row = conn.execute(
            "select id, source, body from rag.chunk where id = 'account#what-is-kurumistock'"
        ).fetchone()
    assert len(news_rows) == len(corpus)
    expected = {f"news:{item.id}": item for item in corpus}
    for chunk_id, source, title, body, dims in news_rows:
        item = expected[chunk_id]
        assert source == chunk_id == f"news:{item.id}"
        assert title == item.title.strip()
        assert body == f"{item.title.strip()}\n{item.summary.strip()}"
        assert dims == 1024
    assert help_row == ("account#what-is-kurumistock", "docs/help/account.md", "帮助正文")


def test_ingest_news_rerun_is_idempotent(rag_db_url, clean_chunks):
    corpus = load_corpus()
    encoder = FakeEncoder()
    first = ingest_news(rag_db_url, encoder=encoder, items=corpus)
    second = ingest_news(rag_db_url, encoder=encoder, items=corpus)
    assert (first.inserted, first.updated) == (len(corpus), 0)
    assert (second.inserted, second.updated) == (0, len(corpus))
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select count(*) from rag.chunk").fetchone()[0] == len(corpus)


def test_ingest_news_skips_items_without_summary(rag_db_url, clean_chunks):
    items = [_news_item(1), _news_item(2, summary=""), _news_item(3, title="  ")]
    stats = ingest_news(rag_db_url, encoder=FakeEncoder(), items=items)
    assert (stats.total_items, stats.ingestable, stats.skipped) == (3, 1, 2)
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select id from rag.chunk").fetchall() == [("news:1",)]


def test_ingest_news_rejects_empty_corpus(rag_db_url, clean_chunks):
    with pytest.raises(Exception, match="没有可入库的新闻"):
        ingest_news(rag_db_url, encoder=FakeEncoder(), items=[])


def test_ingest_news_rolls_back_on_write_failure(rag_db_url, clean_chunks, monkeypatch):
    corpus = load_corpus()

    def flaky(self, query, params_seq, *args, **kwargs):
        raise psycopg.OperationalError("boom")

    monkeypatch.setattr(psycopg.Cursor, "executemany", flaky)
    with pytest.raises(psycopg.Error):
        ingest_news(rag_db_url, encoder=FakeEncoder(), items=corpus)
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select count(*) from rag.chunk").fetchone()[0] == 0


def test_write_news_only_upserts_no_delete(rag_db_url, clean_chunks):
    """write_news 没有 rebuild/delete 路径：别的 source 的行必须原样保留。"""
    with psycopg.connect(rag_db_url) as conn:
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values "
            "(%s, %s, %s, %s, %s::vector)",
            ("trading#limit-order", "docs/help/trading.md", "帮助文档 > 限价单", "帮助正文", ZERO_VECTOR_1024),
        )
    chunks = chunk_news(load_corpus())
    pending = encode_chunks(FakeEncoder(), chunks)
    with psycopg.connect(rag_db_url) as conn:
        register_vector(conn)
        inserted, updated = write_news(conn, pending)
    assert (inserted, updated) == (len(chunks), 0)
    with psycopg.connect(rag_db_url) as conn:
        sources = {row[0] for row in conn.execute("select source from rag.chunk")}
    assert sources == {"docs/help/trading.md"} | {
        f"news:{item.id}" for item in load_corpus()
    }


def test_news_check_schema_reports_missing_table_and_extension():
    """缺表/缺扩展时的报错要提示先 python -m app.rag.migrate（与 ingest 同口径）。"""
    from app.rag.news import check_schema

    class FakeConn:
        """按 SQL 顺序返回两行：to_regclass 的结果行、pg_extension 的查询结果（None 表示不存在）。"""

        def __init__(self, table_row, extension_row):
            self.rows = [table_row, extension_row]

        def execute(self, query: str):
            return self

        def fetchone(self):
            return self.rows.pop(0)

    with pytest.raises(Exception, match="python -m app.rag.migrate"):
        check_schema(FakeConn(table_row=(None,), extension_row=None))
    with pytest.raises(Exception, match="vector 扩展"):
        check_schema(FakeConn(table_row=("rag.chunk",), extension_row=None))


# ---- CLI：fixture / --api 两条入口 ----


def test_cli_requires_a_data_source():
    with pytest.raises(SystemExit):
        news_ingest_main([])
    with pytest.raises(SystemExit):
        news_ingest_main(["--fixture", str(CORPUS_FILE), "--api"])


def test_cli_fixture_without_db_url_exits_2(monkeypatch, capsys):
    code = news_ingest_main(["--fixture", str(CORPUS_FILE)])
    assert code == 2
    err = capsys.readouterr().err
    assert "RAG_DB_URL" in err and "app.rag.migrate" in err


def test_cli_fixture_ingests_idempotently(rag_db_url, clean_chunks, monkeypatch, capsys):
    import app.rag.news_ingest as cli

    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setattr(cli, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())
    assert news_ingest_main(["--fixture", str(CORPUS_FILE), "--batch-size", "10"]) == 0
    first = capsys.readouterr().out
    assert "新增 24 行，更新 0 行" in first and "fixture" in first
    assert news_ingest_main(["--fixture", str(CORPUS_FILE), "--batch-size", "10"]) == 0
    second = capsys.readouterr().out
    assert "新增 0 行，更新 24 行" in second
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select count(*) from rag.chunk").fetchone()[0] == len(load_corpus())


def test_cli_api_missing_env_exits_2_without_leaking_token(rag_db_url, monkeypatch, capsys):
    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setenv("KURUMI_API_URL", "http://127.0.0.1:8080")
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "super-secret-service-token-value")
    code = news_ingest_main(["--api"])
    assert code == 2
    err = capsys.readouterr().err
    assert "KURUMI_USER_JWT" in err
    assert "super-secret-service-token-value" not in err


def test_cli_api_ingests_fetched_news(rag_db_url, clean_chunks, monkeypatch, capsys):
    import app.rag.news_ingest as cli

    async def fake_fetch(credentials, limit):
        return [
            _news_item(101, title="接口新闻一", summary="接口摘要一"),
            _news_item(102, title="接口新闻二", summary=""),
        ]

    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setenv("KURUMI_API_URL", "http://127.0.0.1:8080")
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "s" * 40)
    monkeypatch.setenv("KURUMI_USER_JWT", "u" * 40)
    monkeypatch.setattr(cli, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())
    monkeypatch.setattr(cli, "_fetch_via_api", fake_fetch)
    assert news_ingest_main(["--api", "--limit", "2"]) == 0
    out = capsys.readouterr().out
    assert "list_recent_news" in out and "新增 1 行" in out  # 缺摘要的那条被跳过
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select id from rag.chunk").fetchall() == [("news:101",)]


def test_cli_api_limit_is_validated():
    with pytest.raises(SystemExit):
        news_ingest_main(["--api", "--limit", "0"])
    with pytest.raises(SystemExit):
        news_ingest_main(["--api", "--limit", "101"])


# ---- 新闻 qrels lint ----


def test_news_queries_fixture_passes_lint():
    corpus = load_corpus()
    queries = load_queries()
    assert len(queries) >= MIN_NEWS_QUERIES == 50
    assert lint(queries, corpus) == []
    # id 必须是 nq-NNN，relevant 用 news:<id>
    assert all(query.id.startswith("nq-") for query in queries)
    assert all(part.startswith("news:") for query in queries for part in query.relevant)
    # 六类标注都要有（拒答类要在 note 里写清楚为什么没有答案）
    tags = {tag for query in queries for tag in query.tags}
    assert {"direct", "paraphrase", "colloquial", "time_related", "mixed_lang", "unanswerable"} <= tags
    assert all(query.note for query in queries if "unanswerable" in query.tags)
    # holdout 比例在 10%–30%
    ratio = sum(query.split == "holdout" for query in queries) / len(queries)
    assert 0.10 <= ratio <= 0.30


def test_news_queries_cover_every_corpus_item():
    covered = {chunk for query in load_queries() for chunk in query.relevant}
    assert covered == {f"news:{item.id}" for item in load_corpus()}


def test_news_query_model_validation():
    with pytest.raises(ValueError, match="unanswerable"):
        _nq("nq-001", "有答案吗", ["news:1"], ["unanswerable"])
    with pytest.raises(ValueError, match="unanswerable"):
        _nq("nq-001", "没有答案吗", [], ["direct"])
    with pytest.raises(ValueError, match="multi_hop"):
        _nq("nq-001", "多跳", ["news:1"], ["multi_hop"])
    with pytest.raises(ValueError, match="块 ID 格式"):
        _nq("nq-001", "问题", ["docs/help#x"], ["direct"])
    with pytest.raises(ValueError, match="nq-"):
        _nq("x-001", "问题", ["news:1"], ["direct"])


def test_news_lint_detects_quality_problems():
    corpus = load_corpus()
    good = load_queries()
    errors = lint([good[0], good[0]], corpus)
    assert any("id 重复" in error for error in errors)
    duplicate_query = [good[0], good[0].model_copy(update={"id": "nq-999"})]
    errors = lint(duplicate_query, corpus)
    assert any("问题重复" in error for error in errors)
    errors = lint([good[0]], corpus)
    assert any("至少 50 条" in error for error in errors)
    # 覆盖不到语料
    quoted = good[0].model_copy(update={"relevant": ["news:1"]})
    errors = lint([quoted], corpus)
    assert any("没有任何问题命中" in error for error in errors)
    # holdout 比例越界
    dev_only = [query.model_copy(update={"split": "dev"}) for query in good]
    errors = lint(dev_only, corpus)
    assert any("留出集比例" in error for error in errors)


# ---- 新闻评测：报告、阈值、检索过滤 ----


def _news_scored(queries: list[NewsQuery], *, answerable_top1: float = 0.5842) -> list[ScoredQuery]:
    scored = []
    for query in queries:
        if query.relevant:
            scored.append(
                ScoredQuery(query=query, ranked=tuple(query.relevant), top1=answerable_top1, latency_ms=1.0)
            )
        else:
            scored.append(ScoredQuery(query=query, ranked=("news:99",), top1=0.2, latency_ms=1.0))
    return scored


def test_news_report_uses_news_labels_and_thresholds():
    queries = load_queries()
    dev = [query for query in queries if query.split == "dev"]
    holdout = [query for query in queries if query.split == "holdout"]
    report = build_report(
        chunks=BASELINE_NEWS_CHUNKS,
        chunks_in_db=BASELINE_NEWS_CHUNKS,
        model="fake-encoder",
        dim=1024,
        model_load_s=None,
        dev_scored=_news_scored(dev),
        holdout_scored=_news_scored(holdout),
        eval_s=1.0,
        config_min_score=0.5842,
        corpus="news",
    )
    assert report.corpus == "news"
    assert report.gate_failures == ()
    text = render_markdown(report)
    assert "# RAG 检索评测（真实向量索引，新闻语料）" in text
    assert "新闻语料：24 条 fixture 新闻" in text
    assert "source like 'news:%'" in text
    assert "`rag_min_score_news`" in text
    assert "建议回填 `RAG_MIN_SCORE_NEWS=" in text
    assert "与本次标定一致" in text
    assert "门禁：通过" in text
    data = report_to_json(report)
    assert data["schema_version"] == 2
    assert data["corpus"] == "news"
    assert data["baseline_news_chunks"] == BASELINE_NEWS_CHUNKS
    # v2：threshold 始终为数值；threshold_help/threshold_news 语义不变（news 报告写 threshold_news）
    assert data["threshold"] == pytest.approx(report.dev.threshold)
    assert data["threshold_news"] == pytest.approx(report.dev.threshold)
    assert data["threshold_help"] is None
    assert data["gate"]["passed"] is True


def test_report_json_threshold_fields_for_help_and_news():
    """报告 JSON v2：help/news 的 threshold 都是数值，旧的 threshold_help/threshold_news 语义不变。"""
    from evals.retrieval import RetrievalQuery

    def help_scored():
        answerable = [
            ScoredQuery(
                query=RetrievalQuery(id=f"rq-{index:03d}", query=f"帮助问题 {index}",
                                     relevant=["trading#limit-order"], tags=["direct"]),
                ranked=("trading#limit-order",),
                top1=0.9,
                latency_ms=1.0,
            )
            for index in (1, 2)
        ]
        unanswerable = RetrievalQuery(id="rq-003", query="文档里没有的问题", relevant=[],
                                      tags=["unanswerable"], note="帮助文档里没有答案")
        return answerable + [
            ScoredQuery(query=unanswerable, ranked=("x#y",), top1=0.1, latency_ms=1.0)
        ], answerable

    dev_scored, holdout_answerable = help_scored()
    report = build_report(
        chunks=75,
        chunks_in_db=75,
        model="fake-encoder",
        dim=1024,
        model_load_s=None,
        dev_scored=dev_scored,
        holdout_scored=list(holdout_answerable),
        eval_s=0.1,
    )
    data = report_to_json(report)
    assert data["schema_version"] == 2
    assert data["corpus"] == "help"
    assert data["threshold"] == pytest.approx(report.dev.threshold) == pytest.approx(0.9)
    assert data["threshold_help"] == pytest.approx(0.9)
    assert data["threshold_news"] is None


def test_news_report_gate_fails_when_recall_below_d8():
    queries = load_queries()
    dev = [query for query in queries if query.split == "dev"]
    holdout = [query for query in queries if query.split == "holdout"]
    dev_scored = _news_scored(dev)
    # 前 5 名一个都不命中：R@5 = 0
    dev_scored = [
        ScoredQuery(
            query=item.query,
            ranked=("news:98", "news:97", "news:96", "news:95", "news:94"),
            top1=item.top1,
            latency_ms=1.0,
        )
        for item in dev_scored
    ]
    report = build_report(
        chunks=BASELINE_NEWS_CHUNKS,
        chunks_in_db=BASELINE_NEWS_CHUNKS,
        model="fake-encoder",
        dim=1024,
        model_load_s=None,
        dev_scored=dev_scored,
        holdout_scored=_news_scored(holdout),
        eval_s=1.0,
        corpus="news",
    )
    assert report.gate_failures
    assert report.dev.recall["@5"] < GATE_RECALL_AT_5
    assert "门禁：未通过" in render_markdown(report)


def test_collect_news_passes_sql_source_prefix_and_truncates(monkeypatch):
    """news 评测把 source_prefix 透传给 search（SQL 侧隔离语料），排名按检索顺序截断、top1 取最高余弦。"""
    import evals.rag.__main__ as eval_module
    from app.rag.search import SearchHit

    hits = [
        SearchHit(id="news:2", title="新闻二", body="正文", score=0.8),
        SearchHit(id="news:1", title="新闻一", body="正文", score=0.9),
        SearchHit(id="news:3", title="新闻三", body="正文", score=0.7),
    ]
    calls: list[dict] = []

    def fake_search(text, **kwargs):
        calls.append(kwargs)
        return list(hits)

    monkeypatch.setattr(eval_module, "search", fake_search)
    queries = [_nq("nq-001", "茅台新闻", ["news:1"])]
    scored = collect(
        queries,
        db_url="postgresql://unused",
        encoder=FakeEncoder(),
        rank_depth=2,
        corpus="news",
        search_source_prefix=NEWS_SOURCE_PREFIX,
    )
    assert calls[0]["source_prefix"] == NEWS_SOURCE_PREFIX
    assert calls[0]["corpus"] == "news"
    assert scored[0].ranked == ("news:2", "news:1")  # 截断到 rank_depth=2
    assert scored[0].top1 == pytest.approx(0.9)  # 取最高余弦，不是 hits[0].score


def test_news_chunk_ids_only_counts_news_rows(rag_db_url, clean_chunks):
    with psycopg.connect(rag_db_url) as conn:
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values "
            "(%s, %s, %s, %s, %s::vector), (%s, %s, %s, %s, %s::vector)",
            (
                "account#login",
                "docs/help/account.md",
                "帮助 > 登录",
                "正文",
                ZERO_VECTOR_1024,
                "news:7",
                "news:7",
                "新闻标题",
                "新闻正文",
                ZERO_VECTOR_1024,
            ),
        )
    assert news_chunk_ids(rag_db_url) == {"news:7"}


def _install_fake_news_eval(monkeypatch, *, db_news_ids=None) -> dict:
    """把新闻评测的模型/库/采集换成 fake，只测编排与报告（不加载真实模型）。"""
    import evals.rag.__main__ as eval_module

    state: dict = {"collections": []}
    corpus = load_corpus()
    queries = load_queries()
    expected_ids = {f"news:{item.id}" for item in corpus}

    def fake_collect(queries, *, db_url, encoder, rank_depth, mode="vector", **kwargs):
        state["collections"].append(kwargs)
        return _news_scored(list(queries))

    monkeypatch.setattr(eval_module, "default_db_url", lambda: "postgresql://kurumi:kurumi@127.0.0.1:1/kurumi")
    monkeypatch.setattr(eval_module, "chunk_count", lambda db_url: 75)
    monkeypatch.setattr(
        eval_module, "news_chunk_ids", lambda db_url: expected_ids if db_news_ids is None else set(db_news_ids)
    )
    monkeypatch.setattr(eval_module, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())
    monkeypatch.setattr(eval_module, "collect", fake_collect)
    state["queries"] = queries
    return state


def test_eval_cli_news_mode_orchestration(monkeypatch, capsys, tmp_path):
    import evals.rag.__main__ as eval_module

    state = _install_fake_news_eval(monkeypatch)
    out = tmp_path / "news.md"
    assert eval_module.main(["--db", "--corpus", "news", "--out", str(out)]) == 0
    captured = capsys.readouterr()
    assert "# RAG 检索评测（真实向量索引，新闻语料）" in captured.out
    assert "门禁通过" in captured.err
    text = out.read_text(encoding="utf-8")
    assert "RAG_MIN_SCORE_NEWS" in text
    # 新闻模式传给 collect 的检索参数：SQL 级 source_prefix 只检索 news: 语料
    assert state["collections"]
    for options in state["collections"]:
        assert options["corpus"] == "news"
        assert options["search_source_prefix"] == NEWS_SOURCE_PREFIX


def test_eval_cli_news_mode_requires_news_rows(monkeypatch, capsys):
    import evals.rag.__main__ as eval_module

    _install_fake_news_eval(monkeypatch, db_news_ids=set())
    assert eval_module.main(["--db", "--corpus", "news"]) == 1
    err = capsys.readouterr().err
    assert "不一致" in err and "news_ingest" in err


def test_eval_cli_news_mode_rejects_both(monkeypatch):
    import evals.rag.__main__ as eval_module

    with pytest.raises(SystemExit):
        eval_module.main(["--db", "--corpus", "news", "--mode", "both"])


def test_news_threshold_is_calibrated_in_config():
    """新闻阈值按真实 RSS 快照标定（上线收口，evals/rag/news/real/）；T7 的 fixture 标定值是 0.5842。"""
    settings = RagSettings()
    assert settings.rag_min_score_news == pytest.approx(0.5442)
    assert 0.0 < settings.rag_min_score_news < 1.0
    assert settings.rag_min_score_news != 0.0


# ---- 服务检索装配（app/rag_retrieval.py）：帮助文档 + 新闻两路合并（T7 收尾） ----


def _hit(chunk_id: str, score: float, *, published_at: datetime | None = None) -> SearchHit:
    # 新闻命中默认带「刚发布」的时间：服务默认只用最近 RAG_NEWS_MAX_AGE_DAYS=30 天的新闻
    if published_at is None and chunk_id.startswith(NEWS_SOURCE_PREFIX):
        published_at = datetime.now(UTC)
    return SearchHit(id=chunk_id, title=f"标题 {chunk_id}", body="正文", score=score, published_at=published_at)


def _retriever_settings(**overrides):
    from app.config import Settings

    values = dict(
        AGENT_SERVICE_TOKEN=TEST_SERVICE_TOKEN,
        JWT_SECRET=TEST_JWT_SECRET,
        RAG_ENABLED="true",
        RAG_DB_URL="postgresql://kurumi:kurumi@127.0.0.1:5433/kurumi",
        RAG_EMBEDDING_MODEL="fake-embedding",
        **overrides,
    )
    return Settings(**values)


def _retriever_with_fake_search(
    monkeypatch,
    by_corpus: dict[str, list[SearchHit]],
    *,
    top_k: int = 5,
    calls=None,
    errors: dict[str, Exception] | None = None,
    settings: dict[str, str] | None = None,
):
    """构造 build_retriever，把模型与 search() 换成 fake，记录每路调用参数。

    ``by_corpus`` 是 search() 的**原始返回**（可以混排 help / news 块），用来验证 rag_retrieval
    自己按 id 前缀过滤语料。
    """
    import app.rag_retrieval as rag_retrieval

    class FakeST:
        def __init__(self, *args, **kwargs):
            pass

    def fake_search(text, **kw):
        if calls is not None:
            calls.append((text, kw))
        if errors and kw["corpus"] in errors:
            raise errors[kw["corpus"]]
        return list(by_corpus.get(kw["corpus"], []))

    monkeypatch.setattr(rag_retrieval, "SentenceTransformerEncoder", FakeST)
    monkeypatch.setattr(rag_retrieval, "search", fake_search)
    return build_retriever(_retriever_settings(RAG_TOP_K=str(top_k), **(settings or {})))


def test_overfetch_k_takes_four_times_top_k_with_cap():
    from app.rag_retrieval import overfetch_k

    assert overfetch_k(5) == 20
    assert overfetch_k(1) == 4
    assert overfetch_k(30) == 100  # 30 * 4 > MAX_TOP_K(100)，封顶


def test_build_retriever_merges_help_and_news_by_score(monkeypatch):
    calls: list[tuple[str, dict]] = []
    retriever = _retriever_with_fake_search(
        monkeypatch,
        {
            "help": [_hit("trading#limit-order", 0.6)],
            "news": [_hit("news:1", 0.9), _hit("news:2", 0.7)],
        },
        calls=calls,
    )
    hits = retriever("最近白酒板块有什么消息")
    # 两路结果按余弦分数降序合并：新闻命中排在帮助文档命中前面
    assert [hit.id for hit in hits] == ["news:1", "news:2", "trading#limit-order"]
    # 帮助文档与新闻各检索一路，按顺序调用；每路 k 是 overfetch 后的深度（top_k=5 → 20），
    # 阈值显式取各语料标定值（help 0.535 / news 0.5442）
    assert [kw["corpus"] for _, kw in calls] == ["help", "news"]
    settings = RagSettings()
    expected_min_scores = {"help": settings.rag_min_score_help, "news": settings.rag_min_score_news}
    for _, kw in calls:
        assert kw["k"] == 20
        assert kw["min_score"] == expected_min_scores[kw["corpus"]]
        assert kw["db_url"] == "postgresql://kurumi:kurumi@127.0.0.1:5433/kurumi"


def test_build_retriever_filters_mixed_corpus_ids_per_path(monkeypatch):
    """search(corpus=...) 只选阈值、不过滤语料：两路返回的混排 id 必须按前缀各自过滤。"""
    retriever = _retriever_with_fake_search(
        monkeypatch,
        {
            # 帮助文档一路的原始结果里混进了新闻块
            "help": [_hit("news:9", 0.99), _hit("trading#limit-order", 0.6)],
            # 新闻一路的原始结果里混进了帮助文档块
            "news": [_hit("news:1", 0.9), _hit("account#login", 0.95)],
        },
    )
    hits = retriever("问题")
    assert [hit.id for hit in hits] == ["news:1", "trading#limit-order"]


def test_build_retriever_truncates_to_rag_top_k(monkeypatch):
    retriever = _retriever_with_fake_search(
        monkeypatch,
        {"help": [], "news": [_hit("news:1", 0.9), _hit("news:2", 0.8), _hit("news:3", 0.7)]},
        top_k=2,
    )
    assert [hit.id for hit in retriever("问题")] == ["news:1", "news:2"]


def test_build_retriever_keeps_one_help_hit_when_news_scores_higher(monkeypatch):
    """语料配额：新闻分数整体更高时，用最高分帮助文档命中替换最后一条，帮助文档不被挤掉。"""
    retriever = _retriever_with_fake_search(
        monkeypatch,
        {"help": [_hit("account#login", 0.3)], "news": [_hit("news:1", 0.9), _hit("news:2", 0.8)]},
        top_k=2,
    )
    hits = retriever("问题")
    assert len(hits) == 2
    assert [hit.id for hit in hits] == ["news:1", "account#login"]


def test_build_retriever_returns_help_only_when_news_corpus_is_empty(monkeypatch):
    help_hits = [_hit("account#login", 0.8), _hit("trading#limit-order", 0.7)]
    retriever = _retriever_with_fake_search(monkeypatch, {"help": help_hits, "news": []})
    assert retriever("怎么登录") == help_hits


def test_build_retriever_isolates_corpus_search_errors(monkeypatch):
    """两路异常隔离：某一路失败只降级这一路，另一路照常返回；两路都失败返回空列表。"""
    from app.rag.search import SearchError

    help_hits = [_hit("account#login", 0.8)]
    news_raise = _retriever_with_fake_search(
        monkeypatch,
        {"help": help_hits},
        errors={"news": SearchError("检索失败：模拟新闻")},
    )
    assert news_raise("问题") == help_hits

    news_hits = [_hit("news:1", 0.9)]
    help_raise = _retriever_with_fake_search(
        monkeypatch,
        {"news": news_hits},
        errors={"help": SearchError("检索失败：模拟帮助")},
    )
    assert help_raise("问题") == news_hits

    both_raise = _retriever_with_fake_search(
        monkeypatch,
        {},
        errors={"help": SearchError("失败"), "news": RuntimeError("失败")},
    )
    assert both_raise("问题") == []


def test_merge_hits_dedupes_by_id_and_sorts_by_score():
    from app.rag_retrieval import merge_hits

    merged = merge_hits([_hit("a", 0.5), _hit("a", 0.9), _hit("b", 0.7)], limit=5)
    assert [(hit.id, hit.score) for hit in merged] == [("a", 0.9), ("b", 0.7)]


def test_merge_hits_rejects_non_positive_limit():
    from app.rag_retrieval import merge_hits

    with pytest.raises(ValueError, match="limit"):
        merge_hits([], limit=0)


# ---- 安全与可用性（DeepSeek 审阅） ----


def test_strip_html_removes_tags_entities_and_script_content():
    assert strip_html("<p>贵州茅台 <b>营收</b>增长</p>") == "贵州茅台 营收 增长"
    assert strip_html("A &amp; B &lt;tag&gt; &#39;x&#39;") == "A & B <tag> 'x'"
    # script/style 的「内容」要整段去掉，不能把代码/样式当正文喂给模型
    assert strip_html("<script>alert('x')</script>正文<style>p{color:red}</style>更多") == "正文 更多"
    assert strip_html("<p>   </p>") == ""
    assert strip_html("") == ""
    assert strip_html(None) == ""


def test_news_body_and_is_ingestable_use_html_cleaned_text():
    item = NewsItem(id=1, title="<b>标题</b>", summary="<p>摘要 &amp; 正文</p>")
    assert is_ingestable(item) is True
    assert news_body(item) == "标题\n摘要 & 正文"
    chunk = chunk_news([item])[0]
    assert (chunk.id, chunk.title, chunk.body) == ("news:1", "标题", "标题\n摘要 & 正文")

    # 只有标签/空白的摘要清洗后为空 → 跳过（只有标签的标题同理）
    assert is_ingestable(NewsItem(id=2, title="标题", summary="<p> </p>")) is False
    assert is_ingestable(NewsItem(id=3, title="<br>", summary="摘要")) is False
    assert chunk_news([NewsItem(id=3, title="<br>", summary="摘要")]) == []


def test_ingest_news_skips_html_only_summaries(rag_db_url, clean_chunks):
    items = [
        _news_item(1),
        NewsItem(id=2, title="只有标签的摘要", summary="<p><br></p>"),
    ]
    stats = ingest_news(rag_db_url, encoder=FakeEncoder(), items=items)
    assert (stats.total_items, stats.ingestable, stats.skipped) == (2, 1, 1)
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select id from rag.chunk").fetchall() == [("news:1",)]


def test_item_from_api_reports_invalid_article_id_without_tokens():
    raw = SimpleNamespace(articleId=0, title="标题", summary="摘要", link=None, publishedAt=None)
    with pytest.raises(NewsIngestError, match="articleId=0") as excinfo:
        item_from_api(raw)
    message = str(excinfo.value)
    assert "jwt" not in message.lower() and "token" not in message.lower()


@pytest.mark.anyio
async def test_fetch_recent_news_reports_invalid_article_id():
    client = FakeKurumiClient(
        items=[SimpleNamespace(articleId=0, title="标题", summary="摘要", link=None, publishedAt=None)]
    )
    with pytest.raises(NewsIngestError, match="articleId=0") as excinfo:
        await fetch_recent_news(client, user_token="secret-jwt", limit=5)
    assert "secret-jwt" not in str(excinfo.value)


def test_display_api_url_strips_userinfo_and_path():
    shown = display_api_url("https://ops:secret-pass@kurumi.internal:8443/internal/agent/v1?x=1")
    assert shown == "https://kurumi.internal:8443"
    assert "ops" not in shown and "secret-pass" not in shown
    # 解析不了的 URL 不回显原始值
    assert display_api_url("not a url") == "<invalid-url>"


def test_cli_api_print_does_not_leak_credentials(rag_db_url, clean_chunks, monkeypatch, capsys):
    import app.rag.news_ingest as cli

    async def fake_fetch(credentials, limit):
        return [_news_item(101, title="接口新闻", summary="接口摘要")]

    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setenv("KURUMI_API_URL", "https://ops:super-secret@kurumi.test:8080/internal/agent/v1")
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "s" * 40)
    monkeypatch.setenv("KURUMI_USER_JWT", "u" * 40)
    monkeypatch.setattr(cli, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())
    monkeypatch.setattr(cli, "_fetch_via_api", fake_fetch)
    assert news_ingest_main(["--api", "--limit", "2"]) == 0
    captured = capsys.readouterr()
    assert "super-secret" not in captured.out and "super-secret" not in captured.err
    assert "ops" not in captured.err  # userinfo 不打印
    assert "https://kurumi.test:8080" in captured.err


def test_cli_fixture_does_not_validate_limit(rag_db_url, clean_chunks, monkeypatch, capsys):
    """--limit 只对 --api 有意义：--fixture 传越界值也不应挡下入库（DeepSeek 审阅）。"""
    import app.rag.news_ingest as cli

    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setattr(cli, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())
    assert news_ingest_main(["--fixture", str(CORPUS_FILE), "--limit", "0"]) == 0
    assert news_ingest_main(["--fixture", str(CORPUS_FILE), "--limit", "1000"]) == 0
    assert "24 条" in capsys.readouterr().err


# ---- help 评测的语料隔离（库里同时有 help+news 行时只评帮助文档） ----


def test_help_eval_isolates_news_chunks(rag_db_url, clean_chunks):
    """库里有新闻行时，help 评测要排除 news: 块：否则新闻块会挤进帮助文档候选、污染 D8/T5 指标。"""
    from pgvector import Vector

    from app.rag.ingest import ingest
    from app.rag.search import query_text
    from evals.rag import RANK_DEPTH
    from evals.retrieval import RetrievalQuery

    ingest(rag_db_url, encoder=FakeEncoder(), batch_size=16)
    question = "怎么下市价单"
    query = RetrievalQuery(id="rq-001", query=question, relevant=["trading#market-order"], tags=["direct"])
    encoder = FakeEncoder()
    help_only = collect([query], db_url=rag_db_url, encoder=encoder, rank_depth=RANK_DEPTH)

    # 插入一条与查询向量完全相同的新闻行（余弦 1.0）：不隔离时必然排第一，证明需要隔离
    vector = encoder.encode([query_text(question)])[0]
    with psycopg.connect(rag_db_url) as conn:
        register_vector(conn)
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values (%s, %s, %s, %s, %s)",
            ("news:1", "news:1", "新闻标题", "新闻正文", Vector(vector)),
        )
    polluted = collect([query], db_url=rag_db_url, encoder=encoder, rank_depth=RANK_DEPTH)
    assert polluted[0].ranked[0] == "news:1"

    isolated = collect(
        [query],
        db_url=rag_db_url,
        encoder=encoder,
        rank_depth=RANK_DEPTH,
        search_source_prefix="docs/help/",
    )
    assert all(not chunk_id.startswith("news:") for chunk_id in isolated[0].ranked)
    # 隔离后的排名/top1 与只有帮助文档时完全一致（指标不被新闻语料污染）
    assert isolated[0].ranked == help_only[0].ranked
    assert isolated[0].top1 == pytest.approx(help_only[0].top1)


def test_eval_cli_help_isolates_news_chunks_when_news_rows_present(monkeypatch, capsys):
    """help CLI 在有新闻行时把 depth=全表行数、exclude_prefix=news: 传给 collect；无新闻行时行为不变。"""
    import evals.rag.__main__ as eval_module
    from evals.retrieval import load_chunks

    state: dict = {"collections": []}

    def fake_collect(queries, *, db_url, encoder, rank_depth, mode="vector", **kwargs):
        state["collections"].append(kwargs)
        results = []
        for item in queries:
            if item.relevant:
                ranked = tuple(item.relevant) + tuple(f"zzz#filler{i}" for i in range(rank_depth))
                results.append(
                    ScoredQuery(query=item, ranked=ranked[:rank_depth], top1=0.9, latency_ms=1.0)
                )
            else:
                results.append(
                    ScoredQuery(
                        query=item, ranked=("zzz#filler",) * rank_depth, top1=0.1, latency_ms=1.0
                    )
                )
        return results

    monkeypatch.setattr(eval_module, "default_db_url", lambda: "postgresql://kurumi:kurumi@127.0.0.1:1/kurumi")
    monkeypatch.setattr(eval_module, "chunk_count", lambda db_url: len(load_chunks()))
    monkeypatch.setattr(eval_module, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())
    monkeypatch.setattr(eval_module, "collect", fake_collect)

    # 库内有 1 条新闻行：help 两模式都用 SQL 级 source_prefix="docs/help/" 隔离语料
    monkeypatch.setattr(eval_module, "news_chunk_ids", lambda db_url: {"news:1"})
    state["collections"].clear()
    assert eval_module.main(["--db", "--mode", "both"]) == 0
    assert state["collections"]
    for kwargs in state["collections"]:
        assert kwargs == {"search_source_prefix": "docs/help/"}

    # 纯帮助文档库：不传隔离参数（T4/T5 默认行为不变）
    monkeypatch.setattr(eval_module, "news_chunk_ids", lambda db_url: set())
    state["collections"].clear()
    assert eval_module.main(["--db"]) == 0
    assert state["collections"] == [{}, {}]  # 开发集 + 留出集各一次，均不带额外参数


# ---- 上线收口：发布时间（rag 迁移 V2）、增量入库、过期清理、登录换 JWT、漏取告警 ----

BEIJING = ZoneInfo("Asia/Shanghai")


def _dated_item(article_id: int, published_at: datetime | None, *, summary: str | None = None) -> NewsItem:
    return NewsItem(
        id=article_id,
        title=f"新闻标题 {article_id}",
        summary=f"新闻摘要 {article_id}" if summary is None else summary,
        published_at=published_at,
    )


def test_naive_published_at_is_read_as_beijing_time():
    item = NewsItem.model_validate({"id": 1, "title": "t", "summary": "s", "publishedAt": "2026-10-31 15:40"})
    assert item.published_at == datetime(2026, 10, 31, 15, 40, tzinfo=BEIJING)
    aware = NewsItem.model_validate({"id": 2, "title": "t", "summary": "s", "publishedAt": "2026-10-31T07:40:00Z"})
    assert aware.published_at == datetime(2026, 10, 31, 7, 40, tzinfo=UTC)  # 带时区的不改
    assert chunk_news([item])[0].published_at == item.published_at


def test_ingest_writes_published_at(rag_db_url, clean_chunks):
    published = datetime(2026, 10, 31, 15, 40, tzinfo=BEIJING)
    stats = ingest_news(rag_db_url, encoder=FakeEncoder(), items=[_dated_item(1, published), _dated_item(2, None)])
    assert stats.pre_existing is None  # 默认不多查已有行（--fixture/评测入库只连一次库）
    tracked = ingest_news(rag_db_url, encoder=FakeEncoder(), items=[_dated_item(1, published)], track_existing=True)
    assert tracked.pre_existing == 1
    with psycopg.connect(rag_db_url) as conn:
        rows = dict(conn.execute("select id, published_at from rag.chunk order by id").fetchall())
    assert rows == {"news:1": published, "news:2": None}


class CountingEncoder(FakeEncoder):
    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []

    def encode(self, texts, *, batch_size=None):
        self.texts.extend(texts)
        return super().encode(texts, batch_size=batch_size)


def test_only_changed_skips_unchanged_news(rag_db_url, clean_chunks):
    published = datetime(2026, 10, 31, 15, 40, tzinfo=BEIJING)
    items = [_dated_item(1, published), _dated_item(2, published)]
    ingest_news(rag_db_url, encoder=FakeEncoder(), items=items)

    encoder = CountingEncoder()
    stats = ingest_news(rag_db_url, encoder=encoder, items=items, only_changed=True)
    assert (stats.unchanged, stats.encoded, stats.written, stats.pre_existing) == (2, 0, 0, 2)
    assert encoder.texts == []

    # 摘要变了 / 发布时间变了 / 新条目：只编码这三条
    changed = [
        _dated_item(1, published, summary="改过的摘要"),
        _dated_item(2, published + timedelta(hours=1)),
        _dated_item(3, published),
    ]
    encoder = CountingEncoder()
    stats = ingest_news(rag_db_url, encoder=encoder, items=changed, only_changed=True)
    assert (stats.unchanged, stats.encoded, stats.inserted, stats.updated) == (0, 3, 1, 2)
    assert len(encoder.texts) == 3


def test_prune_deletes_only_old_dated_news(rag_db_url, clean_chunks):
    now = datetime.now(UTC)
    ingest_news(
        rag_db_url,
        encoder=FakeEncoder(),
        items=[_dated_item(1, now - timedelta(days=40)), _dated_item(2, now - timedelta(days=1)), _dated_item(3, None)],
    )
    with psycopg.connect(rag_db_url) as conn:  # 一行帮助文档：published_at 为 null、前缀不同，不能被删
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values (%s, %s, %s, %s, %s::vector)",
            ("trading#market-order", "docs/help/trading.md", "帮助", "正文", ZERO_VECTOR_1024),
        )
    assert prune_news(rag_db_url, older_than=now - timedelta(days=30)) == 1
    with psycopg.connect(rag_db_url) as conn:
        ids = [row[0] for row in conn.execute("select id from rag.chunk order by id").fetchall()]
    assert ids == ["news:2", "news:3", "trading#market-order"]
    with pytest.raises(ValueError, match="时区"):
        prune_news(rag_db_url, older_than=datetime(2026, 1, 1))


def test_cli_prune_only_does_not_load_model(rag_db_url, clean_chunks, monkeypatch, capsys):
    import app.rag.news_ingest as cli

    ingest_news(rag_db_url, encoder=FakeEncoder(), items=[_dated_item(1, datetime.now(UTC) - timedelta(days=40))])
    monkeypatch.setenv("RAG_DB_URL", rag_db_url)

    def no_model(*args, **kwargs):
        raise AssertionError("只清理时不该加载模型")

    monkeypatch.setattr(cli, "SentenceTransformerEncoder", no_model)
    assert news_ingest_main(["--prune-older-than-days", "30"]) == 0
    assert "新闻 1 行" in capsys.readouterr().out
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select count(*) from rag.chunk").fetchone()[0] == 0


def test_cli_requires_a_source_or_prune():
    with pytest.raises(SystemExit):
        news_ingest_main([])
    with pytest.raises(SystemExit):
        news_ingest_main(["--prune-older-than-days", "0"])


def test_cli_api_only_changed_and_missed_warning(rag_db_url, clean_chunks, monkeypatch, capsys):
    import app.rag.news_ingest as cli

    published = datetime(2026, 10, 31, 15, 40, tzinfo=BEIJING)
    batch = [_dated_item(1, published), _dated_item(2, published)]

    async def fake_fetch(credentials, limit):
        return batch

    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setenv("KURUMI_API_URL", "http://127.0.0.1:8080")
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "s" * 40)
    monkeypatch.setenv("KURUMI_USER_JWT", "u" * 40)
    monkeypatch.setattr(cli, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())
    monkeypatch.setattr(cli, "_fetch_via_api", fake_fetch)

    # 空库第一次跑：全是新条目是初始状态，不告警
    assert news_ingest_main(["--api", "--limit", "2", "--only-changed"]) == 0
    assert "可能超过了" not in capsys.readouterr().err
    # 第二轮：都已在库里且没变 → 不告警、不加载模型、不重新编码
    def no_model(*args, **kwargs):
        raise AssertionError("一条都没变时不该加载模型")

    monkeypatch.setattr(cli, "SentenceTransformerEncoder", no_model)
    assert news_ingest_main(["--api", "--limit", "2", "--only-changed"]) == 0
    captured = capsys.readouterr()
    assert "可能超过了" not in captured.err
    assert "未变：2 条" in captured.out and "未加载模型" in captured.out
    monkeypatch.setattr(cli, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())
    # 库里已有新闻、这一轮取满 limit 条却全是新条目 → 可能漏取告警（退出码仍是 0）
    batch[:] = [_dated_item(3, published), _dated_item(4, published)]
    assert news_ingest_main(["--api", "--limit", "2", "--only-changed"]) == 0
    assert "可能超过了" in capsys.readouterr().err


def test_possibly_missed():
    assert possibly_missed(fetched=100, limit=100, pre_existing=0, news_before=50)
    assert not possibly_missed(fetched=100, limit=100, pre_existing=1, news_before=50)
    assert not possibly_missed(fetched=99, limit=100, pre_existing=0, news_before=50)
    # 空库第一次跑：全是新条目是初始状态，不是漏取
    assert not possibly_missed(fetched=100, limit=100, pre_existing=0, news_before=0)


def test_api_credentials_accepts_login_instead_of_jwt(monkeypatch):
    monkeypatch.setenv("KURUMI_API_URL", "http://127.0.0.1:8080")
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "s" * 40)
    monkeypatch.setenv("KURUMI_INGEST_EMAIL", "ingest@example.com")
    monkeypatch.setenv("KURUMI_INGEST_PASSWORD", "pw-secret-value")
    credentials = api_credentials()
    assert credentials.user_jwt is None and credentials.login == ("ingest@example.com", "pw-secret-value")
    assert "pw-secret-value" not in repr(credentials) and "s" * 40 not in repr(credentials)
    # JWT 优先
    monkeypatch.setenv("KURUMI_USER_JWT", "u" * 40)
    assert api_credentials().user_jwt == "u" * 40 and api_credentials().login is None
    # 只有邮箱没有密码：报缺变量
    monkeypatch.delenv("KURUMI_USER_JWT")
    monkeypatch.delenv("KURUMI_INGEST_PASSWORD")
    with pytest.raises(NewsIngestError, match="KURUMI_INGEST_PASSWORD"):
        api_credentials()


@pytest.mark.anyio
async def test_login_for_jwt_success_and_failures_do_not_leak():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/login"
        body = request.read().decode()
        if "good" in body:
            return httpx.Response(200, json={"api_token": "jwt-from-login", "user_id": 1})
        if "notoken" in body:
            return httpx.Response(200, json={"user_id": 1})
        return httpx.Response(401, json={"detail": "bad"})

    async with httpx.AsyncClient(base_url="http://kurumi.test", transport=httpx.MockTransport(handler)) as http:
        assert await login_for_jwt(http, "a@example.com", "good") == "jwt-from-login"
        with pytest.raises(NewsIngestError, match="HTTP 401") as excinfo:
            await login_for_jwt(http, "a@example.com", "wrong-password-value")
        assert "wrong-password-value" not in str(excinfo.value) and "a@example.com" not in str(excinfo.value)
        with pytest.raises(NewsIngestError, match="api_token"):
            await login_for_jwt(http, "a@example.com", "notoken")


def test_news_window_drops_old_and_undated_news(monkeypatch):
    now = datetime.now(UTC)
    by_corpus = {
        "help": [],
        "news": [
            _hit("news:1", 0.9, published_at=now - timedelta(days=40)),  # 过期
            SearchHit(id="news:2", title="无日期", body="正文", score=0.85),  # 没有发布时间（V2 前入库）
            _hit("news:3", 0.8, published_at=now - timedelta(days=2)),
        ],
    }
    retriever = _retriever_with_fake_search(monkeypatch, by_corpus)
    assert [hit.id for hit in retriever("最近有什么新闻")] == ["news:3"]
    # RAG_NEWS_MAX_AGE_DAYS=0：不按时间过滤
    retriever = _retriever_with_fake_search(monkeypatch, by_corpus, settings={"RAG_NEWS_MAX_AGE_DAYS": "0"})
    assert [hit.id for hit in retriever("最近有什么新闻")] == ["news:1", "news:2", "news:3"]


def test_within_news_window_boundary():
    from app.rag_retrieval import within_news_window

    now = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    hits = [
        _hit("news:1", 0.9, published_at=now - timedelta(days=30)),  # 恰好在边界上：保留
        _hit("news:2", 0.9, published_at=now - timedelta(days=30, seconds=1)),
    ]
    assert [hit.id for hit in within_news_window(hits, max_age_days=30, now=now)] == ["news:1"]


def test_news_max_age_days_config():
    assert RagSettings().rag_news_max_age_days == 30
    with pytest.raises(Exception, match="RAG_NEWS_MAX_AGE_DAYS"):
        RagSettings(RAG_NEWS_MAX_AGE_DAYS="-1")


def test_format_context_labels_news_publish_time_in_beijing_time():
    from app.citations import format_context

    news = SearchHit(
        id="news:2", title="白酒板块走弱", body="正文", score=0.9,
        published_at=datetime(2026, 10, 31, 7, 40, tzinfo=UTC),
    )
    help_hit = SearchHit(id="trading#market-order", title="市价单", body="正文", score=0.8)
    context = format_context([news, help_hit])
    assert "[1] 白酒板块走弱（发布于 2026-10-31 15:40）\n正文" in context
    assert "[2] 市价单\n正文" in context


def test_cli_prunes_even_when_fetch_fails(rag_db_url, clean_chunks, monkeypatch, capsys):
    """清理是保底动作：--api 取数失败时照常清理过期新闻，退出码仍报失败。"""
    import app.rag.news_ingest as cli

    ingest_news(rag_db_url, encoder=FakeEncoder(), items=[_dated_item(1, datetime.now(UTC) - timedelta(days=40))])

    async def failing_fetch(credentials, limit):
        raise NewsIngestError("调用 Java 内部接口 list_recent_news 失败：backend_unavailable（HTTP 503）")

    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setenv("KURUMI_API_URL", "http://127.0.0.1:8080")
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "s" * 40)
    monkeypatch.setenv("KURUMI_USER_JWT", "u" * 40)
    monkeypatch.setattr(cli, "_fetch_via_api", failing_fetch)
    assert news_ingest_main(["--api", "--limit", "100", "--prune-older-than-days", "30"]) == 1
    assert "新闻 1 行" in capsys.readouterr().out
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select count(*) from rag.chunk").fetchone()[0] == 0


def test_cli_does_not_ingest_news_that_this_run_would_prune(rag_db_url, clean_chunks, monkeypatch, capsys):
    """带 --prune-older-than-days 时早于截止时间的新闻不入库，避免「写入 → 删除 → 下一轮重新编码」的抖动。"""
    import app.rag.news_ingest as cli

    now = datetime.now(UTC)
    batch = [_dated_item(1, now - timedelta(days=40)), _dated_item(2, now - timedelta(days=1)), _dated_item(3, None)]

    async def fake_fetch(credentials, limit):
        return batch

    encoder = CountingEncoder()
    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setenv("KURUMI_API_URL", "http://127.0.0.1:8080")
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "s" * 40)
    monkeypatch.setenv("KURUMI_USER_JWT", "u" * 40)
    monkeypatch.setattr(cli, "SentenceTransformerEncoder", lambda *args, **kwargs: encoder)
    monkeypatch.setattr(cli, "_fetch_via_api", fake_fetch)
    assert news_ingest_main(["--api", "--limit", "100", "--only-changed", "--prune-older-than-days", "30"]) == 0
    assert "跳过发布时间早于 30 天前的新闻 1 条" in capsys.readouterr().err
    assert len(encoder.texts) == 2  # 只编码 news:2 与没有发布时间的 news:3
    with psycopg.connect(rag_db_url) as conn:
        ids = [row[0] for row in conn.execute("select id from rag.chunk order by id").fetchall()]
    assert ids == ["news:2", "news:3"]

    # 取到的全是过期新闻：不报「没有可入库的新闻」，正常结束
    batch = [_dated_item(1, now - timedelta(days=40))]
    assert news_ingest_main(["--api", "--limit", "100", "--prune-older-than-days", "30"]) == 0
    assert "本轮没有要入库的新闻" in capsys.readouterr().out


def test_cli_warns_when_prune_days_shorter_than_news_window(rag_db_url, clean_chunks, monkeypatch, capsys):
    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setenv("RAG_NEWS_MAX_AGE_DAYS", "90")
    assert news_ingest_main(["--prune-older-than-days", "30"]) == 0
    assert "小于 RAG_NEWS_MAX_AGE_DAYS=90" in capsys.readouterr().err
    monkeypatch.setenv("RAG_NEWS_MAX_AGE_DAYS", "30")
    assert news_ingest_main(["--prune-older-than-days", "30"]) == 0
    assert "RAG_NEWS_MAX_AGE_DAYS" not in capsys.readouterr().err


def test_api_requires_https_for_non_loopback_url(monkeypatch):
    """服务令牌、JWT、登录密码都经 KURUMI_API_URL 发送：非本机地址必须 https（与 MCP 适配器同一规则）。"""
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "s" * 40)
    monkeypatch.setenv("KURUMI_INGEST_EMAIL", "ingest@example.com")
    monkeypatch.setenv("KURUMI_INGEST_PASSWORD", "pw-secret-value")
    for ok in ("https://api.example.com", "http://localhost:8080", "http://127.0.0.1:8080", "http://[::1]:8080"):
        monkeypatch.setenv("KURUMI_API_URL", ok)
        assert api_credentials().api_url == ok
    monkeypatch.setenv("KURUMI_API_URL", "http://ops:pw-in-url@backend:8080")
    with pytest.raises(NewsIngestError, match="ALLOW_INSECURE_INTERNAL_HTTP") as excinfo:
        api_credentials()
    assert "pw-in-url" not in str(excinfo.value) and "backend" not in str(excinfo.value)
    monkeypatch.setenv("ALLOW_INSECURE_INTERNAL_HTTP", "true")
    assert api_credentials().api_url == "http://ops:pw-in-url@backend:8080"
    monkeypatch.setenv("KURUMI_API_URL", "ftp://backend")
    with pytest.raises(NewsIngestError, match="http:// 或 https://"):
        api_credentials()


def test_cli_prunes_even_when_nothing_changed(rag_db_url, clean_chunks, monkeypatch, capsys):
    """--only-changed 一条都没变时跳过加载模型，但 --prune-older-than-days 仍照常执行。"""
    import app.rag.news_ingest as cli

    now = datetime.now(UTC)
    recent = _dated_item(2, now - timedelta(days=1))
    ingest_news(rag_db_url, encoder=FakeEncoder(), items=[_dated_item(1, now - timedelta(days=40)), recent])

    async def fake_fetch(credentials, limit):
        return [recent]

    def no_model(*args, **kwargs):
        raise AssertionError("一条都没变时不该加载模型")

    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setenv("KURUMI_API_URL", "http://127.0.0.1:8080")
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "s" * 40)
    monkeypatch.setenv("KURUMI_USER_JWT", "u" * 40)
    monkeypatch.setattr(cli, "SentenceTransformerEncoder", no_model)
    monkeypatch.setattr(cli, "_fetch_via_api", fake_fetch)
    assert news_ingest_main(["--api", "--limit", "100", "--only-changed", "--prune-older-than-days", "30"]) == 0
    out = capsys.readouterr().out
    assert "未加载模型" in out and "新闻 1 行" in out
    with psycopg.connect(rag_db_url) as conn:
        assert [row[0] for row in conn.execute("select id from rag.chunk").fetchall()] == ["news:2"]


def test_real_news_set_is_consistent_and_lints_clean():
    """真实 RSS 快照：66 条全部可入库、条数等于基线，93 条标注覆盖全部语料且 lint 通过。"""
    from evals.rag.news import BASELINE_REAL_NEWS_CHUNKS, NEWS_SETS

    spec = NEWS_SETS["real"]
    corpus_file, queries_file, baseline = spec.corpus_file, spec.queries_file, spec.baseline_chunks
    corpus = load_corpus(corpus_file)
    queries = load_queries(queries_file)
    assert len(corpus) == len(chunk_news(corpus)) == baseline == BASELINE_REAL_NEWS_CHUNKS == 66
    assert lint(queries, corpus) == []
    assert len(queries) == 93
    # 拒答里既有跑题的简单负例，也有贴着语料实体的近似负例
    hard = [q for q in queries if "hard_negative" in q.tags]
    assert len(hard) == 8 and all(not q.relevant and q.note.startswith("近似负例") for q in hard)
    assert all(item.published_at is not None for item in corpus)


def test_news_report_labels_real_snapshot():
    refusal = {"tags": ("unanswerable",), "note": "语料里没有"}
    dev = [_nq("nq-001", "问题一", ["news:1"]), _nq("nq-002", "拒答一", **refusal)]
    holdout = [
        _nq("nq-003", "问题二", ["news:1"], split="holdout"),
        _nq("nq-004", "拒答二", split="holdout", **refusal),
    ]
    report = build_report(
        chunks=66, chunks_in_db=66, model="m", dim=1024, model_load_s=None,
        dev_scored=_news_scored(dev), holdout_scored=_news_scored(holdout),
        eval_s=1.0, corpus="news", news_set="real",
    )
    text = render_markdown(report)
    assert "真实 RSS 快照" in text and "不是真实新闻" not in text and "偏离基线" not in text
    data = report_to_json(report)
    assert data["news_set"] == "real" and data["baseline_news_chunks"] == 66


def test_eval_cli_mismatch_hint_is_actionable(rag_db_url, clean_chunks, monkeypatch, capsys):
    """库内新闻行与所选语料不一致时：报错写明语料集，多出来的行先 delete 再入库（upsert 删不掉）。"""
    from evals.rag.__main__ import main as eval_main

    ingest_news(rag_db_url, encoder=FakeEncoder(), items=[_news_item(999)])
    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    assert eval_main(["--db", "--corpus", "news", "--news-set", "real"]) == 1
    err = capsys.readouterr().err
    assert "--news-set real" in err and "delete from rag.chunk where source like 'news:%'" in err
    assert "evals/rag/news/real/corpus.yaml" in err


def test_display_path_falls_back_to_absolute_path(tmp_path):
    from evals.rag.__main__ import AGENT_ROOT, _display_path

    assert _display_path(AGENT_ROOT / "evals" / "rag" / "news" / "corpus.yaml") == "evals/rag/news/corpus.yaml"
    outside = tmp_path / "corpus.yaml"
    assert _display_path(outside) == str(outside)



def test_hard_negatives_are_reported_separately_and_not_gated():
    """近似负例（hard_negative）不计入拒答拦截与 D8 门禁，只单独报告被阈值拦下的条数。"""
    refusal = {"tags": ("unanswerable",), "note": "语料里没有"}
    hard = {"tags": ("unanswerable", "hard_negative"), "note": "近似负例：有相关报道但没有这个细节"}
    dev = [
        _nq("nq-001", "问题一", ["news:1"]),
        _nq("nq-002", "简单负例", **refusal),
        _nq("nq-003", "近似负例", **hard),
    ]
    scored = _news_scored(dev)
    # 让近似负例的 top1 高于阈值（检索到了相关报道）：不能把拒答门禁打红
    scored[2] = ScoredQuery(query=scored[2].query, ranked=("news:1",), top1=0.9, latency_ms=1.0)
    metrics = evaluate_split("dev", scored)
    assert (metrics.unanswerable, metrics.rejected, metrics.rejection_rate) == (1, 1, 1.0)
    assert (metrics.hard_negatives, metrics.hard_negative_rejected) == (1, 0)
    table = metrics_table(metrics, metrics)
    assert "近似负例" in table and "0/1" in table
    with pytest.raises(ValueError, match="hard_negative"):
        _nq("nq-004", "只标近似负例", ["news:1"], tags=("hard_negative",))
