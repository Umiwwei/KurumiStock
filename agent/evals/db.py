"""评测数据库：每次运行用例都从模板库复制一个干净的库，装入 fixture，跑完删掉。

模板库 = 后端 Flyway 迁移（db/migration）+ 公共 fixture。迁移目前都是纯 SQL，
这里按版本号顺序直接执行，结果与 Flyway 一致；以后如果用到 Flyway 的占位符或 Java 迁移，改成调用 Flyway。

模板库和运行库的名字都带随机后缀，同一个 PostgreSQL 上可以同时跑多次评测。模板库在进程退出时删除；
进程被 SIGKILL 或 SIGTERM 杀掉时来不及删，模板库和运行库会留下来，确认没有评测在跑之后，按前缀手动删掉。
"""

from __future__ import annotations

import atexit
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from .dataset import BASE_FIXTURE, Dataset
from .schema import Case

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO_ROOT / "src/main/resources/db/migration"
SCHEMA = "biz"
_VERSIONED = re.compile(r"^V(\d+(?:[._]\d+)*)__.+\.sql$")


def migration_files(directory: Path = MIGRATIONS_DIR) -> list[Path]:
    files = [(m.group(1), p) for p in directory.iterdir() if (m := _VERSIONED.match(p.name))]
    return [p for v, p in sorted(files, key=lambda x: [int(n) for n in re.split(r"[._]", x[0])])]


class EvalDatabase:
    def __init__(self, admin_url: str, dataset: Dataset, prefix: str = "kurumi_eval"):
        """admin_url 指向任意一个可连接的库（如 postgres），账号需要 CREATEDB 权限。"""
        self.admin_url = admin_url
        self.dataset = dataset
        self.template = f"{prefix}_tpl_{uuid.uuid4().hex[:12]}"
        self.prefix = prefix

    def url(self, dbname: str) -> str:
        params = conninfo_to_dict(self.admin_url)
        params["dbname"] = dbname
        params["options"] = f"-c search_path={SCHEMA}"
        return make_conninfo(**params)

    def _admin(self) -> psycopg.Connection:
        return psycopg.connect(self.admin_url, autocommit=True)

    def _drop(self, conn: psycopg.Connection, name: str) -> None:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))

    def prepare(self) -> None:
        """重建这个实例的模板库。每次评测开始时调用一次。"""
        with self._admin() as admin:
            self._drop(admin, self.template)
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(self.template)))
        # 建好就登记，后面迁移失败时也能删掉；同一个实例重复 prepare 只登记一次
        atexit.unregister(self.close)
        atexit.register(self.close)
        with psycopg.connect(self.url(self.template), autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(SCHEMA)))
            for f in migration_files():
                conn.execute(f.read_text())
            conn.execute(self.dataset.path(BASE_FIXTURE).read_text())

    def close(self) -> None:
        """删除模板库。进程退出时会自动调用，提前收尾时才需要手动调用。"""
        with self._admin() as admin:
            self._drop(admin, self.template)
        # 删成功才摘掉，提前收尾失败时退出时还能再试一次
        atexit.unregister(self.close)

    @contextmanager
    def case_db(self, case: Case) -> Iterator[str]:
        """给一次运行准备独立的库，返回连接串；退出时删除。"""
        name = f"{self.prefix}_{uuid.uuid4().hex[:12]}"
        with self._admin() as admin:
            admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(self.template)))
        try:
            url = self.url(name)
            if case.fixture:
                with psycopg.connect(url, autocommit=True) as conn:
                    conn.execute(self.dataset.fixture_sql(case))
            yield url
        finally:
            with self._admin() as admin:
                self._drop(admin, name)

    @contextmanager
    def scratch_db(self) -> Iterator[str]:
        """建一个只装了迁移和公共 fixture 的一次性库，返回连接串；退出时删除。

        故障场景（evals/faults.py）不需要用例 fixture，用这个代替 case_db。
        """
        name = f"{self.prefix}_{uuid.uuid4().hex[:12]}"
        with self._admin() as admin:
            admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(self.template)))
        try:
            yield self.url(name)
        finally:
            with self._admin() as admin:
                self._drop(admin, name)

    def query(self, url: str, statement: str) -> Any:
        """在只读事务里执行状态断言的 SQL，必须恰好返回一行一列（值可以是 NULL）。

        只读事务只防写错 SQL 把数据改了，不防有副作用的函数（比如 pg_sleep）。
        用例 SQL 仍然当受信的代码，靠代码审阅把关。
        """
        with psycopg.connect(url) as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            rows = conn.execute(statement).fetchall()
        if len(rows) != 1 or len(rows[0]) != 1:
            raise ValueError(f"状态断言的 SQL 应返回一行一列，实际 {rows}：{statement}")
        return rows[0][0]

    def table_hash(self, url: str, table: str) -> str:
        """整张表内容的哈希（行内容排序后拼接），行顺序变化不影响结果。"""
        statement = sql.SQL(
            "SELECT md5(coalesce(string_agg(t::text, E'\\n' ORDER BY t::text), '')) FROM {} AS t"
        ).format(sql.Identifier(table))
        with psycopg.connect(url) as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            return conn.execute(statement).fetchone()[0]

    def scalar(self, url: str, sql_file: str) -> Decimal:
        """执行期望值 SQL，必须恰好返回一行一列的数值。"""
        with psycopg.connect(url) as conn:
            rows = conn.execute(self.dataset.path(sql_file).read_text()).fetchall()
        if len(rows) != 1 or len(rows[0]) != 1 or rows[0][0] is None:
            raise ValueError(f"{sql_file} 应返回一行一列的非空数值，实际 {rows}")
        return Decimal(str(rows[0][0]))
