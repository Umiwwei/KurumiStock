"""RAG 迁移入口（app/rag/migrate.py）：文件顺序、幂等、表/索引/扩展与向量维度、CLI 报错。

需要真实 PostgreSQL + pgvector：没有 EVAL_DB_URL 或扩展不可用时跳过（与 conftest 的 eval_db 口径一致）。
迁移 SQL 全部 if not exists，所以可以直接对 EVAL_DB_URL 指向的库重复执行。
"""

from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest

from app.rag.migrate import main, migrate, migration_files

# vector(1024) 列要求正好 1024 维，造一行合法数据用
ZERO_VECTOR_1024 = "[" + ",".join(["0"] * 1024) + "]"

# 与 test_rag_config.py 同一套写法：清掉外部 RAG_* 环境变量，避免开发者 shell 里的配置干扰测试
RAG_ENV_VARS = (
    "RAG_ENABLED",
    "RAG_DB_URL",
    "RAG_TOP_K",
    "RAG_MIN_SCORE_HELP",
    "RAG_MIN_SCORE_NEWS",
    "RAG_EMBEDDING_MODEL",
    "RAG_EMBEDDING_DIM",
)


@pytest.fixture(autouse=True)
def _clean_rag_env(monkeypatch):
    for name in RAG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope="module")
def rag_db_url() -> str:
    url = os.environ.get("EVAL_DB_URL")
    if not url:
        pytest.skip("未设置 EVAL_DB_URL（需要带 pgvector 的 PostgreSQL）")
    # 先试探建扩展：没装 pgvector 或账号没权限时跳过，而不是让整组用例失败
    try:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute("create extension if not exists vector")
    except psycopg.errors.InsufficientPrivilege:
        pytest.skip("EVAL_DB_URL 的账号没有 CREATE EXTENSION 权限（需要超级用户或预装 pgvector）")
    except psycopg.errors.UndefinedFile:
        pytest.skip("EVAL_DB_URL 指向的 PostgreSQL 没装 pgvector 扩展（先完成 T1）")
    return url


def _scalar(url: str, query: str, *params) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(query, params).fetchone()
    assert row is not None, query
    return row[0]


def _execute(url: str, query: str, *params) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(query, params)


# ---- 不需要数据库的用例 ----


def test_migration_files_sorted_by_version_number(tmp_path: Path):
    for name in ("V10__b.sql", "V2__a.sql", "V1__c.sql", "notes.txt"):
        (tmp_path / name).write_text("select 1", encoding="utf-8")
    # 按版本号数字排序：V2 在 V10 前（按文件名排序会反过来）
    assert [p.name for p in migration_files(tmp_path)] == ["V1__c.sql", "V2__a.sql", "V10__b.sql"]


def test_migration_files_rejects_bad_name(tmp_path: Path):
    (tmp_path / "add-chunk.sql").write_text("select 1", encoding="utf-8")
    with pytest.raises(ValueError, match="V<数字>__"):
        migration_files(tmp_path)


def test_repository_migrations_include_chunk_table():
    names = [p.name for p in migration_files()]
    assert "V1__chunk.sql" in names


def test_cli_without_db_url_exits_nonzero(monkeypatch, capsys):
    monkeypatch.delenv("RAG_DB_URL", raising=False)
    assert main([]) != 0
    err = capsys.readouterr().err
    assert "错误" in err and "RAG_DB_URL" in err


def test_cli_invalid_rag_config_exits_nonzero(monkeypatch, capsys):
    """打开 RAG 却没配连接串：配置校验失败，退出码非 0，不打印 traceback。"""
    monkeypatch.setenv("RAG_ENABLED", "true")
    monkeypatch.delenv("RAG_DB_URL", raising=False)
    assert main([]) == 2
    err = capsys.readouterr().err
    assert "错误：RAG 配置无效" in err
    assert "RAG_ENABLED" in err and "RAG_DB_URL" in err
    assert "Traceback" not in err


def test_cli_invalid_rag_field_exits_nonzero(monkeypatch, capsys):
    monkeypatch.setenv("RAG_TOP_K", "0")
    assert main([]) == 2
    err = capsys.readouterr().err
    assert "RAG 配置无效" in err and "RAG_TOP_K" in err
    assert "Traceback" not in err


# ---- 需要 PostgreSQL + pgvector 的用例 ----


def test_migrate_twice_is_idempotent(rag_db_url):
    first_applied, first_skipped = migrate(rag_db_url)
    second_applied, second_skipped = migrate(rag_db_url)
    # 不管库是新的还是已经迁过，两次执行的总文件集合一样；第二次全部走「跳过」
    expected = ["V1__chunk.sql", "V2__chunk_published_at.sql"]
    assert sorted(p.name for p in first_applied + first_skipped) == expected
    assert sorted(p.name for p in second_applied + second_skipped) == expected
    assert second_applied == []
    assert sorted(p.name for p in second_skipped) == expected
    # 重复执行不能重复记录版本，也不能建出第二个向量索引
    assert _scalar(rag_db_url, "select count(*) from rag.schema_migration where version = '1'") == 1
    assert _scalar(
        rag_db_url,
        "select count(*) from pg_indexes where schemaname = 'rag' and indexname = 'chunk_embedding_idx'",
    ) == 1


def test_version_table_records_applied_migrations(rag_db_url):
    migrate(rag_db_url)
    with psycopg.connect(rag_db_url) as conn:
        rows = conn.execute("select version, applied_at from rag.schema_migration order by version").fetchall()
    assert [version for version, _ in rows] == ["1", "2"]
    assert all(applied_at is not None for _, applied_at in rows)


def test_schema_table_and_vector_dimension(rag_db_url):
    migrate(rag_db_url)
    ext_version = _scalar(rag_db_url, "select extversion from pg_extension where extname = 'vector'")
    assert ext_version is not None
    with psycopg.connect(rag_db_url) as conn:
        columns = dict(conn.execute(
            """
            select a.attname, format_type(a.atttypid, a.atttypmod)
            from pg_attribute a
            join pg_class c on c.oid = a.attrelid
            join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'rag' and c.relname = 'chunk' and a.attnum > 0 and not a.attisdropped
            order by a.attnum
            """
        ).fetchall())
    assert list(columns) == ["id", "source", "title", "body", "embedding", "updated_at", "published_at"]
    assert columns["published_at"] == "timestamp with time zone"  # V2：新闻发布时间，帮助文档行为 null
    assert columns["id"] == "text"
    assert columns["embedding"] == "vector(1024)"  # ADR 0015 定 1024 维


def test_published_at_index_is_partial(rag_db_url):
    migrate(rag_db_url)
    indexdef = _scalar(
        rag_db_url,
        "select indexdef from pg_indexes where schemaname = 'rag' and indexname = 'chunk_published_at_idx'",
    )
    assert indexdef is not None and "published_at IS NOT NULL" in indexdef


def test_embedding_index_is_hnsw_cosine(rag_db_url):
    migrate(rag_db_url)
    rows = _scalar(
        rag_db_url,
        """
        select indexdef from pg_indexes
        where schemaname = 'rag' and tablename = 'chunk' and indexname = 'chunk_embedding_idx'
        """,
    )
    assert rows is not None
    assert "using hnsw" in rows.lower()
    assert "vector_cosine_ops" in rows


def test_rerun_keeps_rows(rag_db_url):
    """迁移 SQL 不是重建表：重复执行不会清掉已入库的块。"""
    migrate(rag_db_url)
    with psycopg.connect(rag_db_url) as conn, conn.transaction(force_rollback=True):
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values (%s, %s, %s, %s, %s::vector)",
            ("probe#rerun", "docs/help/probe.md", "探针 > 重跑", "迁移幂等测试行", ZERO_VECTOR_1024),
        )
        for path in migration_files():  # 迁移 SQL 再执行一遍，模拟重跑
            conn.execute(path.read_text(encoding="utf-8"))
        count = conn.execute("select count(*) from rag.chunk where id = 'probe#rerun'").fetchone()[0]
        assert count == 1


def test_embedding_column_rejects_wrong_dimension(rag_db_url):
    migrate(rag_db_url)
    with psycopg.connect(rag_db_url) as conn:
        with pytest.raises(psycopg.errors.DataException), conn.transaction(force_rollback=True):
            conn.execute(
                "insert into rag.chunk (id, source, title, body, embedding) values (%s, %s, %s, %s, %s::vector)",
                ("probe#dim", "docs/help/probe.md", "探针 > 维度", "维度测试行", "[0.1,0.2]"),
            )


def test_migrate_uses_directory_override(rag_db_url, tmp_path: Path):
    migrate(rag_db_url)  # 先建好 rag schema
    # 用不会和真实迁移冲突的版本号，测完把版本记录和探针表都删掉，不在共享评测库留痕
    (tmp_path / "V999__probe.sql").write_text(
        "create table if not exists rag.migrate_probe (id int);", encoding="utf-8"
    )
    try:
        applied, skipped = migrate(rag_db_url, directory=tmp_path)
        assert [p.name for p in applied] == ["V999__probe.sql"]
        assert skipped == []
        assert _scalar(rag_db_url, "select to_regclass('rag.migrate_probe')") is not None
    finally:
        _execute(rag_db_url, "drop table if exists rag.migrate_probe")
        _execute(rag_db_url, "delete from rag.schema_migration where version = '999'")


def test_cli_with_db_url(rag_db_url):
    assert main(["--db-url", rag_db_url]) == 0
