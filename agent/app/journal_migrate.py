"""显式迁移独立 Agent 状态 schema；AGENT_MIGRATION_DB_URL 使用迁移身份，运行时不得建表。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import psycopg


def migrate(url: str) -> None:
    directory = Path(__file__).resolve().parents[1] / "db" / "runtime"
    with psycopg.connect(url) as conn:
        conn.execute("select pg_advisory_xact_lock(642912408)")
        conn.execute("create schema if not exists agent_runtime")
        conn.execute("create table if not exists agent_runtime.schema_migration "
                     "(version integer primary key, checksum text not null)")
        done = dict(conn.execute("select version,checksum from agent_runtime.schema_migration").fetchall())
        for path in sorted(directory.glob("V*__*.sql"), key=lambda p: int(p.name.split('__')[0][1:])):
            version = int(path.name.split("__")[0][1:])
            sql = path.read_text()
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if version in done:
                if done[version] != checksum:
                    raise ValueError("已经执行的 Agent 状态迁移被修改")
                continue
            conn.execute(sql)
            conn.execute("insert into agent_runtime.schema_migration values (%s,%s)", (version, checksum))


if __name__ == "__main__":
    url = os.environ.get("AGENT_MIGRATION_DB_URL")
    if not url:
        raise SystemExit("需要设置 AGENT_MIGRATION_DB_URL（独立迁移账号）")
    try:
        migrate(url)
    except (psycopg.Error, ValueError):
        raise SystemExit("Agent 状态迁移失败，请检查迁移身份、数据库和版本；连接串未写入日志") from None
    print("Agent 状态迁移完成")
