"""把 agent/db/rag/*.sql 应用到 RAG 向量库（docs/agent/p2-rag-plan.md §4.1、D1）。

- 不进 Flyway 主链：Java 侧不读向量表，表结构由这个入口建；
- 不是服务启动流程的一部分（D3）：发布/部署时显式执行，避免启动时依赖建表与模型下载；
- 幂等：迁移 SQL 全部用 if not exists 写，重复执行结果相同。

用法：

    RAG_DB_URL=postgresql://kurumi:kurumi@localhost:5433/kurumi python -m app.rag.migrate
    python -m app.rag.migrate --db-url postgresql://... [--dir agent/db/rag]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import psycopg

from app.config import RagSettings

# app/rag/migrate.py -> agent/，与建表 SQL 同仓
RAG_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "db" / "rag"

# 迁移文件名约定：V<数字>__<描述>.sql
_VERSIONED = re.compile(r"^V(\d+)__.+\.sql$")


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


def default_db_url() -> str | None:
    """默认连接串取 settings.rag_db_url（环境变量 RAG_DB_URL）。

    迁移只需要 RAG 配置，所以用 RagSettings 构造，不要求 Agent 服务的必填密钥。
    """
    url = RagSettings().rag_db_url
    return url.get_secret_value() if url is not None else None


def migrate(db_url: str, directory: Path = RAG_MIGRATIONS_DIR) -> list[Path]:
    """按版本号顺序执行目录里的全部 SQL，返回执行过的文件。

    所有文件在同一个事务里执行：中途失败整批回滚，不会留下半套表结构。
    """
    files = _versioned_files(directory)
    if not files:
        raise FileNotFoundError(f"迁移目录里没有 .sql 文件: {directory}")
    with psycopg.connect(db_url) as conn:
        for _, path in files:
            conn.execute(path.read_text(encoding="utf-8"))
    return [path for _, path in files]


def _redact(message: str, secret: str) -> str:
    """错误信息里带出连接串时替换掉，避免把密码写进日志（RAG_DB_URL 用 SecretStr）。"""
    return message.replace(secret, "***") if secret else message


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.rag.migrate",
        description="应用 agent/db/rag 下的 SQL 迁移（幂等，可重复执行）",
    )
    parser.add_argument("--db-url", help="向量库连接串，默认取环境变量 RAG_DB_URL")
    parser.add_argument("--dir", type=Path, default=RAG_MIGRATIONS_DIR, help="迁移 SQL 目录，默认 agent/db/rag")
    args = parser.parse_args(argv)

    db_url = args.db_url or default_db_url()
    if not db_url:
        print("错误：没有配置向量库连接串。请设置环境变量 RAG_DB_URL，或用 --db-url 指定。", file=sys.stderr)
        return 2
    try:
        applied = migrate(db_url, args.dir)
    except (psycopg.Error, OSError) as exc:
        print(f"错误：RAG 迁移失败：{_redact(str(exc), db_url)}", file=sys.stderr)
        return 1
    for path in applied:
        print(f"已执行 {path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
