"""端到端评测的独立 Agent / RAG 库；不使用部署环境已有的运行时库。"""

from __future__ import annotations

import os
import re
import shlex
import sys
import uuid

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.journal_migrate import migrate
from app.release import get_profile


def drop(admin_url: str, name: str) -> None:
    if not re.fullmatch(r"kurumi_eval_(?:runtime|rag)_[0-9a-f]{12}", name):
        raise ValueError("只能清理本次评测创建的独立库")
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def prepare(admin_url: str) -> dict[str, str]:
    made: list[str] = []

    def create(kind: str) -> tuple[str, str]:
        name = f"kurumi_eval_{kind}_{uuid.uuid4().hex[:12]}"
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        made.append(name)
        parameters = conninfo_to_dict(admin_url)
        parameters["dbname"] = name
        return name, make_conninfo(**parameters)

    try:
        name, url = create("runtime")
        migrate(url)
        values = {"EVAL_CREATED_RUNTIME_DB": name, "AGENT_DB_URL": url}
        profile = get_profile(os.environ.get("AGENT_RELEASE_PROFILE"))
        rag = profile.rag if profile else os.environ.get("RAG_ENABLED", "").lower() in ("true", "1")
        if rag:
            name, url = create("rag")
            values.update(EVAL_CREATED_RAG_DB=name, RAG_DB_URL=url)
        return values
    except BaseException:
        for name in made:
            drop(admin_url, name)
        raise


def main() -> int:
    admin = os.environ["EVAL_DB_URL"]
    try:
        if sys.argv[1:] == ["cleanup"]:
            for key in ("EVAL_CREATED_RUNTIME_DB", "EVAL_CREATED_RAG_DB"):
                if name := os.environ.get(key):
                    drop(admin, name)
        elif sys.argv[1:] == ["prepare"]:
            print("\n".join(f"export {key}={shlex.quote(value)}" for key, value in prepare(admin).items()))
        else:
            raise ValueError("参数必须是 prepare 或 cleanup")
    except (ValueError, psycopg.Error):
        print("评测状态库准备/清理失败，请检查 EVAL_DB_URL 与建库权限", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
