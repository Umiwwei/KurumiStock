"""帮助文档入库（app/rag/ingest.py）与编码器（app/rag/encoder.py）。

不依赖模型下载：入库路径全部用确定性 FakeEncoder；真实模型只在 T3 验收时手动跑一次（见 p2-rag-plan §5 T3）。
数据库用例需要真实 PostgreSQL + pgvector：没有 EVAL_DB_URL 时跳过（沿用 conftest 的 eval_db 口径）。
为了不在 EVAL_DB_URL 指向的共享库里留数据，测试模块在同一个实例里建一个临时库，用例之间清空 rag.chunk，
模块结束时删库。
"""

from __future__ import annotations

import builtins
import hashlib
import math
import random
import subprocess
import sys
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.rag.encoder import SentenceTransformerEncoder
from app.rag.ingest import (
    IngestError,
    chunk_title,
    encode_chunks,
    ingest,
    main,
    select_chunks,
    source_for,
    write_chunks,
)
from app.rag.migrate import migrate
from evals.rag import BASELINE_HELP_CHUNKS
from evals.retrieval import Chunk, load_chunks

AGENT_DIR = Path(__file__).resolve().parents[1]

# 与 test_rag_migrate.py / test_rag_config.py 同一套写法：清掉外部 RAG_* 环境变量，避免开发者 shell 的配置干扰测试
RAG_ENV_VARS = (
    "RAG_ENABLED",
    "RAG_DB_URL",
    "RAG_TOP_K",
    "RAG_MIN_SCORE_HELP",
    "RAG_MIN_SCORE_NEWS",
    "RAG_EMBEDDING_MODEL",
    "RAG_EMBEDDING_DIM",
)

# vector(1024) 列要求正好 1024 维，造一行合法数据用
ZERO_VECTOR_1024 = "[" + ",".join(["0"] * 1024) + "]"


@pytest.fixture(autouse=True)
def _clean_rag_env(monkeypatch):
    for name in RAG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


class FakeEncoder:
    """确定性假编码器：同一文本永远得到同一个归一化向量；文本变了向量就变（能验证 upsert 是否重编码）。"""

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
    """按 batch_size 分批编码时应有的每批条数（末批可能不足）。"""
    sizes = [batch_size] * (total // batch_size)
    if total % batch_size:
        sizes.append(total % batch_size)
    return sizes


def _embedding_texts(url: str, ids: Sequence[str]) -> dict[str, str]:
    """embedding::text 直接比较写入前后的向量文本（不需要 register_vector）。"""
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "select id, embedding::text from rag.chunk where id = any(%s)", (list(ids),)
        ).fetchall()
    return dict(rows)


# ---- 数据库夹具：临时库 + 用例间清空 ----


def _create_temp_database(admin_url: str) -> tuple[str, str]:
    """在 EVAL_DB_URL 的实例里建一个临时库，返回 (库名, 连接串)；账号没有 CREATEDB 时跳过。"""
    name = f"kurumi_rag_ingest_{uuid.uuid4().hex[:10]}"
    try:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
    except psycopg.errors.InsufficientPrivilege:
        pytest.skip("EVAL_DB_URL 的账号没有 CREATEDB 权限，跳过入库的数据库用例")
    # eval_db.url() 会带 search_path=biz，但临时库里没有 biz schema（RAG 迁移只建 rag schema 和 public 里的
    # vector 扩展），所以只换库名、去掉 options，让临时库的行为和真实 RAG 库一致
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


# ---- 不需要数据库的用例 ----


def test_select_chunks_by_source_prefix():
    chunks = load_chunks()
    # 语料基线块数（p2-rag-plan §1 是 75 块，P3 T4 加了 3 节长期记忆）
    assert len(select_chunks(chunks)) == len(chunks) == BASELINE_HELP_CHUNKS
    trading = select_chunks(chunks, ["docs/help/trading"])
    assert len(trading) == len([chunk_id for chunk_id in chunks if chunk_id.startswith("trading#")])
    assert {source_for(chunk.id) for chunk in trading} == {"docs/help/trading.md"}


def test_select_chunks_source_prefix_has_boundary():
    """--source 的前缀不能误伤同名前缀文件：trading 不能匹配 trading-advanced / trading2。"""
    chunks = {
        "trading#a": Chunk(id="trading#a", doc_title="交易", title="甲", text="正文甲"),
        "trading-advanced#b": Chunk(
            id="trading-advanced#b", doc_title="交易进阶", title="乙", text="正文乙"
        ),
        "trading2#c": Chunk(id="trading2#c", doc_title="交易二", title="丙", text="正文丙"),
    }
    assert [chunk.id for chunk in select_chunks(chunks, ["docs/help/trading"])] == ["trading#a"]
    assert [chunk.id for chunk in select_chunks(chunks, ["docs/help/trading.md"])] == ["trading#a"]
    assert len(select_chunks(chunks, ["docs/help"])) == 3


def test_source_for_rejects_bad_chunk_id():
    with pytest.raises(ValueError, match="块 ID"):
        source_for("no-section-id")


def test_encode_chunks_wraps_encoder_runtime_error():
    """编码阶段的 RuntimeError 包装成 IngestError，并带上批次与块范围。"""

    class BrokenEncoder(FakeEncoder):
        def encode(self, texts: Sequence[str], *, batch_size: int | None = None) -> list[list[float]]:
            raise RuntimeError("模型推理失败")

    chunks = [Chunk(id=f"probe#s{i}", doc_title="探针", title=f"节{i}", text="正文") for i in range(3)]
    with pytest.raises(IngestError, match="编码第 1–2 块失败（第 1 批，batch_size=2）"):
        encode_chunks(BrokenEncoder(), chunks, batch_size=2)


def test_select_chunks_rejects_blank_source():
    """--source 是空白或只有 / 时报错；旧实现会把它当「没有过滤」而处理全量。"""
    with pytest.raises(ValueError, match="--source"):
        select_chunks({}, ["/"])
    with pytest.raises(ValueError, match="--source"):
        select_chunks({}, ["   "])


def test_cli_blank_source_is_rejected(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--source", "/"])
    assert exc.value.code != 0
    err = capsys.readouterr().err
    assert "--source" in err
    assert "Traceback" not in err


def test_encoder_dtype_check_covers_all_parameters():
    """dtype 检查遍历全部参数（不只看第一个）：任何一个参数不是 float32 都要报出来。"""

    class FakeTorch:
        float32 = "float32"

    class Param:
        def __init__(self, dtype):
            self.dtype = dtype

    class Model:
        def __init__(self, *dtypes):
            self._params = [Param(dtype) for dtype in dtypes]

        def parameters(self):
            return iter(self._params)

    assert SentenceTransformerEncoder._non_float32_parameter_dtypes(
        Model("float32", "float32"), FakeTorch
    ) == set()
    assert SentenceTransformerEncoder._non_float32_parameter_dtypes(
        Model("float32", "bfloat16"), FakeTorch
    ) == {"bfloat16"}


def test_encode_chunks_rejects_wrong_dimension():
    class ShortEncoder(FakeEncoder):
        def encode(self, texts: Sequence[str], *, batch_size: int | None = None) -> list[list[float]]:
            return [[0.0] * (self.dim - 1) for _ in texts]

    chunk = Chunk(id="probe#first", doc_title="探针", title="第一节", text="正文")
    with pytest.raises(IngestError, match="维度"):
        encode_chunks(ShortEncoder(), [chunk])


class _SchemaProbeConnection:
    """_check_schema 只用 execute(...).fetchone()：按 SQL 关键字返回「表/扩展是否存在」的假连接。"""

    def __init__(self, *, table_exists: bool, extension_exists: bool):
        self.table_exists = table_exists
        self.extension_exists = extension_exists
        self._query = ""

    def execute(self, query: str):
        self._query = query
        return self

    def fetchone(self):
        if "pg_extension" in self._query:
            return (1,) if self.extension_exists else None
        return ("rag.chunk",) if self.table_exists else (None,)


def test_check_schema_reports_missing_table_and_extension():
    """缺 rag.chunk / 缺 vector 扩展都提示先跑 python -m app.rag.migrate，而不是 psycopg 原始报错。"""
    from app.rag.ingest import _check_schema

    with pytest.raises(IngestError, match="app.rag.migrate"):
        _check_schema(_SchemaProbeConnection(table_exists=False, extension_exists=False))
    with pytest.raises(IngestError, match="vector"):
        _check_schema(_SchemaProbeConnection(table_exists=True, extension_exists=False))


def test_print_stats_omits_float32_without_real_model_timings(capsys):
    """fake encoder 没有模型 import/加载耗时：统计输出不应打「float32，CPU」。"""
    from app.rag.ingest import IngestStats, _print_stats

    stats = IngestStats(
        model_name="fake-encoder",
        dim=1024,
        model_import_s=None,
        model_load_s=None,
        total_chunks=3,
        source_chunks=3,
        encoded=3,
        encode_s=0.3,
        inserted=3,
        updated=0,
        cleared=False,
    )
    _print_stats(stats, 16)
    out = capsys.readouterr().out
    assert "fake-encoder" in out and "float32" not in out
    assert "编码：3 块" in out and "新增 3 行" in out


def test_print_stats_shows_timings_for_real_model(capsys):
    from app.rag.ingest import IngestStats, _print_stats

    stats = IngestStats(
        model_name="Qwen/Qwen3-Embedding-0.6B",
        dim=1024,
        model_import_s=1.5,
        model_load_s=2.0,
        total_chunks=3,
        source_chunks=3,
        encoded=3,
        encode_s=0.3,
        inserted=0,
        updated=3,
        cleared=True,
    )
    _print_stats(stats, 16)
    out = capsys.readouterr().out
    assert "float32，CPU" in out
    assert "依赖 import 1.50 s" in out and "加载 2.00 s" in out
    assert "重建：已清空" in out


def test_cli_without_db_url_exits_nonzero(monkeypatch, capsys):
    monkeypatch.delenv("RAG_DB_URL", raising=False)
    assert main([]) != 0
    err = capsys.readouterr().err
    assert "错误" in err and "RAG_DB_URL" in err
    assert "Traceback" not in err


def test_cli_invalid_rag_config_exits_nonzero(monkeypatch, capsys):
    monkeypatch.setenv("RAG_TOP_K", "0")
    assert main([]) == 2
    err = capsys.readouterr().err
    assert "RAG 配置无效" in err and "RAG_TOP_K" in err
    assert "Traceback" not in err


def test_cli_model_load_oserror_prints_message(monkeypatch, capsys):
    """模型目录不存在等 OSError 要给可读错误，而不是 traceback（退出码 1）。"""
    monkeypatch.setenv("RAG_DB_URL", "postgresql://kurumi:kurumi@127.0.0.1:1/kurumi")

    class BrokenEncoder:
        def __init__(self, *args, **kwargs):
            raise OSError("模型目录不存在：/tmp/not-a-model")

    monkeypatch.setattr("app.rag.ingest.SentenceTransformerEncoder", BrokenEncoder)
    assert main([]) == 1
    err = capsys.readouterr().err
    assert "加载向量模型失败" in err and "模型目录不存在" in err
    assert "Traceback" not in err


def test_cli_settings_validation_after_db_url_exits_2(monkeypatch, capsys):
    """default_db_url 通过后构造 RagSettings 仍可能失败：清晰报配置错误、退出 2，不打 traceback。"""
    monkeypatch.setattr(
        "app.rag.ingest.default_db_url",
        lambda: "postgresql://kurumi:kurumi@127.0.0.1:1/kurumi",
    )
    monkeypatch.setenv("RAG_TOP_K", "0")
    assert main([]) == 2
    err = capsys.readouterr().err
    assert "RAG 配置无效" in err
    assert "Traceback" not in err


def test_cli_unknown_source_exits_before_model_load(monkeypatch, capsys):
    """--source 没有匹配块：在加载模型、连库之前就退出（不需要模型依赖，也不会写库）。"""
    monkeypatch.setenv("RAG_DB_URL", "postgresql://kurumi:kurumi@127.0.0.1:1/kurumi")
    assert main(["--source", "docs/help/does-not-exist.md"]) == 2
    err = capsys.readouterr().err
    assert "错误" in err and "does-not-exist.md" in err
    assert "加载向量模型" not in err


def test_importing_encoder_does_not_import_torch_or_sentence_transformers():
    """import app.rag.encoder 不触发 torch / sentence-transformers：没装 rag extra 也能 import、跑假编码器单测。"""
    code = (
        "import sys\n"
        "import app.rag.encoder\n"
        "loaded = sorted(name for name in ('torch', 'sentence_transformers') if name in sys.modules)\n"
        "assert not loaded, f'导入 encoder 时不应加载 {loaded}'\n"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=AGENT_DIR, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_encoder_without_rag_extra_raises_clear_error(monkeypatch):
    """没装 rag extra（sentence-transformers / torch）时，加载模型给带安装提示的 RuntimeError。"""
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name in {"torch", "sentence_transformers"}:
            raise ModuleNotFoundError(f"No module named {name!r}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(RuntimeError, match="uv sync --extra rag"):
        SentenceTransformerEncoder("Qwen/Qwen3-Embedding-0.6B")


# ---- 需要 PostgreSQL + pgvector 的用例（临时库，用例之间清空） ----


def test_cli_rebuild_with_source_is_rejected_and_table_untouched(rag_db_url, clean_chunks, capsys):
    """阻塞问题回归：--rebuild 清空整表、--source 只处理一个文件，一起用会丢数据，必须在入口拒绝。"""
    with psycopg.connect(rag_db_url) as conn:
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values (%s, %s, %s, %s, %s::vector)",
            ("probe#sentinel", "docs/help/probe.md", "探针 > 哨兵", "旧行", ZERO_VECTOR_1024),
        )
    with pytest.raises(SystemExit) as exc:
        main(["--rebuild", "--source", "docs/help/trading.md"])
    assert exc.value.code != 0
    err = capsys.readouterr().err
    assert "--rebuild" in err and "--source" in err and "清空" in err
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select count(*) from rag.chunk").fetchone()[0] == 1


def test_write_chunks_refuses_empty_rebuild(rag_db_url, clean_chunks):
    """空 pending + --rebuild 不能清空表：空库清表没有意义，还会删掉别的 source。"""
    with psycopg.connect(rag_db_url) as conn:
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values (%s, %s, %s, %s, %s::vector)",
            ("probe#sentinel", "docs/help/probe.md", "探针 > 哨兵", "旧行", ZERO_VECTOR_1024),
        )
    with psycopg.connect(rag_db_url) as conn:
        with pytest.raises(IngestError, match="拒绝清空"):
            write_chunks(conn, [], rebuild=True)
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select count(*) from rag.chunk").fetchone()[0] == 1


def test_ingest_without_rag_table_reports_migrate_hint(eval_db):
    """临时库没跑 RAG 迁移：入库报「先运行 python -m app.rag.migrate」，而不是 psycopg 原始错误。"""
    name, url = _create_temp_database(eval_db.admin_url)
    try:
        with pytest.raises(IngestError, match="app.rag.migrate"):
            ingest(url, encoder=FakeEncoder(), batch_size=16)
    finally:
        _drop_temp_database(eval_db.admin_url, name)


def test_ingest_rolls_back_when_write_fails_midway(rag_db_url, clean_chunks, monkeypatch):
    """第 2 批写库失败：整个事务回滚，第 1 批也不会留在表里（不会半套数据）。"""
    real_executemany = psycopg.Cursor.executemany
    calls = {"n": 0}

    def flaky(self, query, params_seq, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("模拟写库中途失败")
        return real_executemany(self, query, params_seq, *args, **kwargs)

    monkeypatch.setattr(psycopg.Cursor, "executemany", flaky)
    with pytest.raises(RuntimeError, match="模拟写库中途失败"):
        ingest(rag_db_url, encoder=FakeEncoder(), batch_size=2)
    assert calls["n"] >= 2
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select count(*) from rag.chunk").fetchone()[0] == 0


def test_ingest_uses_preloaded_chunks_without_rereading_docs(rag_db_url, clean_chunks, monkeypatch):
    """CLI 预检读一次后把 chunks 传给 ingest：入库阶段不再重新解析帮助文档（避免 TOCTOU）。"""
    chunks = load_chunks()

    def boom(*args, **kwargs):
        raise AssertionError("入库阶段不应重新读取帮助文档")

    monkeypatch.setattr("app.rag.ingest.load_chunks", boom)
    stats = ingest(rag_db_url, encoder=FakeEncoder(), chunks=chunks, batch_size=16)
    assert stats.total_chunks == len(chunks)
    assert stats.source_chunks == len(chunks)


def test_ingest_writes_every_help_chunk(rag_db_url, clean_chunks):
    chunks = load_chunks()
    total = len(chunks)
    encoder = FakeEncoder()
    stats = ingest(rag_db_url, encoder=encoder, batch_size=16)
    assert stats.total_chunks == total and stats.source_chunks == total
    assert stats.encoded == total and stats.dim == 1024 and stats.model_name == "fake-encoder"
    assert (stats.inserted, stats.updated, stats.cleared) == (total, 0, False)
    # 按 --batch-size 分批编码，末批可以不足
    assert [len(batch) for batch in encoder.calls] == _expected_batch_sizes(total, 16)
    with psycopg.connect(rag_db_url) as conn:
        rows = conn.execute(
            "select id, source, title, body, vector_dims(embedding) from rag.chunk order by id"
        ).fetchall()
        min_norm, max_norm = conn.execute(
            "select min(vector_norm(embedding)), max(vector_norm(embedding)) from rag.chunk"
        ).fetchone()
    assert len(rows) == total
    by_id = {row[0]: row for row in rows}
    for chunk_id, chunk in chunks.items():
        _, source, title, body, dims = by_id[chunk_id]
        assert source == source_for(chunk_id) == f"docs/help/{chunk_id.split('#')[0]}.md"
        assert title == chunk_title(chunk) == f"{chunk.doc_title} > {chunk.title}"
        assert body == chunk.context
        assert dims == 1024  # ADR 0015：Qwen3-Embedding-0.6B，1024 维
    # FakeEncoder 输出单位向量；真实模型 encode 也设了 normalize_embeddings=True，入库后 L2 范数应≈1
    assert abs(min_norm - 1.0) < 1e-3 and abs(max_norm - 1.0) < 1e-3


def test_ingest_rerun_updates_rows_instead_of_duplicating(rag_db_url, clean_chunks):
    chunks = load_chunks()
    total = len(chunks)
    encoder = FakeEncoder()
    first = ingest(rag_db_url, encoder=encoder, batch_size=16)
    second = ingest(rag_db_url, encoder=encoder, batch_size=16)
    assert (first.inserted, first.updated) == (total, 0)
    assert (second.inserted, second.updated) == (0, total)
    with psycopg.connect(rag_db_url) as conn:
        assert conn.execute("select count(*) from rag.chunk").fetchone()[0] == total


def test_ingest_rebuild_clears_and_rewrites(rag_db_url, clean_chunks):
    total = len(load_chunks())
    ingest(rag_db_url, encoder=FakeEncoder(), batch_size=16)
    with psycopg.connect(rag_db_url) as conn:
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values (%s, %s, %s, %s, %s::vector)",
            ("probe#sentinel", "docs/help/probe.md", "探针 > 哨兵", "重建前的旧行", ZERO_VECTOR_1024),
        )
    stats = ingest(rag_db_url, encoder=FakeEncoder(), rebuild=True, batch_size=16)
    assert stats.cleared is True
    assert (stats.inserted, stats.updated) == (total, 0)
    with psycopg.connect(rag_db_url) as conn:
        ids = {row[0] for row in conn.execute("select id from rag.chunk").fetchall()}
    assert len(ids) == total and "probe#sentinel" not in ids


def test_ingest_source_filter_only_touches_that_file(rag_db_url, clean_chunks):
    """--source 只更新匹配文件；先放一行别的 source 的哨兵，断言它没被删/改。"""
    chunks = load_chunks()
    expected = {chunk_id for chunk_id in chunks if chunk_id.startswith("trading#")}
    with psycopg.connect(rag_db_url) as conn:
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values (%s, %s, %s, %s, %s::vector)",
            ("probe#sentinel", "docs/help/account.md", "哨兵 > 其它文件", "别的 source 的行", ZERO_VECTOR_1024),
        )
    stats = ingest(rag_db_url, encoder=FakeEncoder(), sources=["docs/help/trading"], batch_size=16)
    assert stats.total_chunks == len(chunks) and stats.source_chunks == len(expected)
    with psycopg.connect(rag_db_url) as conn:
        rows = conn.execute("select id, source, body from rag.chunk").fetchall()
    assert {row[0] for row in rows} == expected | {"probe#sentinel"}
    assert {row[1] for row in rows} == {"docs/help/trading.md", "docs/help/account.md"}
    sentinel = next(row for row in rows if row[0] == "probe#sentinel")
    assert sentinel[2] == "别的 source 的行"


def test_ingest_updates_body_and_embedding_when_document_changes(rag_db_url, clean_chunks, tmp_path: Path):
    doc = tmp_path / "probe.md"
    doc.write_text("# 探针文档\n\n<!-- section: first -->\n## 第一节\n旧正文\n", encoding="utf-8")
    first = ingest(rag_db_url, encoder=FakeEncoder(), help_dir=tmp_path, batch_size=16)
    assert first.source_chunks == 1 and (first.inserted, first.updated) == (1, 0)
    before = _embedding_texts(rag_db_url, ["probe#first"])["probe#first"]

    doc.write_text("# 探针文档\n\n<!-- section: first -->\n## 第一节\n新正文，回答变了\n", encoding="utf-8")
    second = ingest(rag_db_url, encoder=FakeEncoder(), help_dir=tmp_path, batch_size=16)
    assert (second.inserted, second.updated) == (0, 1)
    after = _embedding_texts(rag_db_url, ["probe#first"])["probe#first"]
    assert after != before  # 正文变了要重新编码，不能只改 body 不换向量

    with psycopg.connect(rag_db_url) as conn:
        body, source, title = conn.execute(
            "select body, source, title from rag.chunk where id = 'probe#first'"
        ).fetchone()
        count = conn.execute("select count(*) from rag.chunk").fetchone()[0]
    assert body == "探针文档 > 第一节\n新正文，回答变了"
    assert source == "docs/help/probe.md"
    assert title == "探针文档 > 第一节"
    assert count == 1
