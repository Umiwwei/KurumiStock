"""把 agent/db/rag/*.sql 应用到 RAG 向量库（docs/agent/p2-rag-plan.md §4.1、D1）。

- 不进 Flyway 主链：Java 侧不读向量表，表结构由这个入口建；
- 不是服务启动流程的一部分（D3）：发布/部署时显式执行，避免启动时依赖建表与模型下载；
- 幂等：执行过的版本记在 rag.schema_migration，重复执行时直接跳过；V1 为了兼容没有版本表的旧库，
  SQL 仍然全部用 if not exists 写，以后的迁移不必再强行 if not exists（同一版本只会执行一次）。

用法：

    # 生产 / CI：连接串只走环境变量
    RAG_DB_URL=postgresql://kurumi:kurumi@localhost:5433/kurumi python -m app.rag.migrate

    # 本地调试：命令行参数只在这个场景用
    python -m app.rag.migrate --db-url postgresql://... [--dir agent/db/rag]

安全：--db-url 的密码会进 shell history、进程列表（ps）和 CI 日志，不能用于生产或 CI；
生产与 CI 必须用 RAG_DB_URL 环境变量（SecretStr 保存，打印配置时显示为 **********）。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import psycopg
from pydantic import ValidationError

from app.config import RagSettings

# app/rag/migrate.py -> agent/，与建表 SQL 同仓
RAG_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "db" / "rag"

# 迁移文件名约定：V<数字>__<描述>.sql
_VERSIONED = re.compile(r"^V(\d+)__.+\.sql$")

# 版本记录表：和向量表放在同一个 rag schema 里，避免依赖业务库的 Flyway 主链（D1）
_BOOTSTRAP_SQL = """
create schema if not exists rag;
create table if not exists rag.schema_migration (
    version     text primary key,          -- 迁移文件名里的 V<数字>，例如 "1"
    applied_at  timestamptz not null default now()
);
"""


def _versioned_files(directory: Path) -> list[tuple[str, Path]]:
    """目录里的迁移文件，返回 (版本号, 路径)，按版本号数字排序。

    文件名不合法时直接报错：迁移顺序错了比漏执行更难查。
    """
    files: list[tuple[str, Path]] = []
    for path in directory.glob("*.sql"):
        if not path.is_file():
            continue
        match = _VERSIONED.match(path.name)
        if match is None:
            raise ValueError(f"迁移文件名不符合 V<数字>__<描述>.sql：{path.name}")
        files.append((match.group(1), path))
    # 按数字而不是字典序：V2 要排在 V10 前面
    return sorted(files, key=lambda item: int(item[0]))


def migration_files(directory: Path = RAG_MIGRATIONS_DIR) -> list[Path]:
    """迁移目录下的 .sql 文件，按版本号数字顺序返回（V2 在 V10 前）。"""
    return [path for _, path in _versioned_files(directory)]


class ConfigError(Exception):
    """RAG 配置无效。只带字段名，不带配置值，避免把密钥写进日志。"""


def _invalid_fields(exc: ValidationError) -> str:
    names: list[str] = []
    for err in exc.errors():
        loc = err.get("loc") or ()
        name = str(loc[0]) if loc else ""
        if name and name not in names:
            names.append(name)
    # 跨字段校验（model_validator）的错误没有 loc，退回提示涉及的环境变量
    return "、".join(names) or "RAG_ENABLED / RAG_DB_URL"


def default_db_url() -> str | None:
    """默认连接串取 settings.rag_db_url（环境变量 RAG_DB_URL）。

    迁移只需要 RAG 配置，所以用 RagSettings 构造，不要求 Agent 服务的必填密钥。
    配置不合法时抛 ConfigError（只有字段名，不带配置值）。
    """
    try:
        settings = RagSettings()
    except ValidationError as exc:
        raise ConfigError(f"RAG 配置无效：{_invalid_fields(exc)}") from None
    url = settings.rag_db_url
    return url.get_secret_value() if url is not None else None


def migrate(db_url: str, directory: Path = RAG_MIGRATIONS_DIR) -> tuple[list[Path], list[Path]]:
    """按版本号顺序应用迁移，返回 (本次执行的文件, 已应用而跳过的文件)。

    所有语句在同一个事务里执行：中途失败整批回滚，不会留下半套表结构或版本记录。
    已应用的版本记在 rag.schema_migration，重复执行时跳过，所以跑两次结果相同。
    连接账号需要 CREATE EXTENSION / CREATE SCHEMA 权限（V1 会 create extension vector）。
    """
    files = _versioned_files(directory)
    if not files:
        raise FileNotFoundError(f"迁移目录里没有 .sql 文件: {directory}")
    applied: list[Path] = []
    skipped: list[Path] = []
    with psycopg.connect(db_url) as conn:
        conn.execute(_BOOTSTRAP_SQL)
        done = {row[0] for row in conn.execute("select version from rag.schema_migration").fetchall()}
        for version, path in files:
            if version in done:
                skipped.append(path)
                continue
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("insert into rag.schema_migration (version) values (%s)", (version,))
            applied.append(path)
    return applied, skipped


def _redact(message: str, secret: str) -> str:
    """错误信息里带出连接串时替换掉，避免把密码写进日志（RAG_DB_URL 用 SecretStr）。"""
    return message.replace(secret, "***") if secret else message


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.rag.migrate",
        description="应用 agent/db/rag 下的 SQL 迁移（幂等，可重复执行）",
    )
    parser.add_argument(
        "--db-url",
        help=(
            "向量库连接串，默认取环境变量 RAG_DB_URL。仅供本地调试：密码会进 shell history、"
            "进程列表和 CI 日志，生产与 CI 必须用 RAG_DB_URL 环境变量"
        ),
    )
    parser.add_argument("--dir", type=Path, default=RAG_MIGRATIONS_DIR, help="迁移 SQL 目录，默认 agent/db/rag")
    args = parser.parse_args(argv)

    try:
        db_url = args.db_url or default_db_url()
    except ConfigError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if not db_url:
        print("错误：没有配置向量库连接串。请设置环境变量 RAG_DB_URL，或用 --db-url 指定。", file=sys.stderr)
        return 2
    try:
        applied, skipped = migrate(db_url, args.dir)
    except (psycopg.Error, OSError) as exc:
        print(f"错误：RAG 迁移失败：{_redact(str(exc), db_url)}", file=sys.stderr)
        return 1
    for path in skipped:
        print(f"跳过（已应用） {path.name}")
    for path in applied:
        print(f"已执行 {path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
