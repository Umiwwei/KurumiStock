"""生成股票搜索词（拼音全拼、拼音首字母、手工别名）：stock_search_term 表的种子数据。

search_stocks 按代码、名称、别名、拼音搜索股票（docs/adr/0030-stock-search-terms-and-pg-trgm.md）。
拼音从股票名称离线生成，俗称手工维护在 db/stock_aliases.csv 里，都不依赖外部数据源。

用法（需要 pypinyin；从数据库读股票时还需要 psycopg）：

    # 开发环境：从演示数据里的股票列表生成 src/main/resources/db/demo/afterMigrate__stock_search_terms.sql
    uv run --with pypinyin==0.55.0 python3 db/gen_stock_search_terms.py

    # 其他环境：从一个现成的库读 stock_info，生成的 SQL 自己拿去执行。
    # 连接串里不要写密码（会进 shell 历史和进程列表）：用 ~/.pgpass，或者事先 export PGPASSWORD
    uv run --with pypinyin==0.55.0 --with 'psycopg[binary]' python3 db/gen_stock_search_terms.py \\
        --db-url postgresql://user@host:5432/kurumi --schema biz --output /tmp/stock_search_terms.sql

生成的 SQL 可以重复执行，只给 stock_info 里已经存在的股票写搜索词，所以要在股票写入之后执行。
多音字读错时不要改生成结果：在 db/stock_aliases.csv 里给这只股票加一行正确的拼音。
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO_SQL = ROOT / "src/main/resources/db/demo/afterMigrate.sql"
ALIASES = ROOT / "db/stock_aliases.csv"
OUT = ROOT / "src/main/resources/db/demo/afterMigrate__stock_search_terms.sql"

MAX_TERM = 64  # stock_search_term.term 的长度
ROWS_PER_INSERT = 500

# afterMigrate.sql 里 stock_info 的一行：('600519', '贵州茅台', '上海证券交易所'),
_STOCK_ROW = re.compile(r"^\('(\d{6})', '((?:[^']|'')*)', '(?:[^']|'')*'\)[,]?$")
# 名称前面的交易状态标记（后面必须跟汉字，避免误伤 TCL科技 这类以字母开头的名称）
_PREFIX = re.compile(r"^(?:退市|S\*ST|\*ST|SST|ST|PT|XD|XR|DR|N|C)(?=[一-鿿])", re.IGNORECASE)
# 名称后面的标记：万科A、深物业B、埃夫特-U、九号公司-WD、左江退（至少留两个字，不动「进退」这类两个字的名称）
_SUFFIX = re.compile(r"(?:-[A-Z]{1,2}|(?<=[一-鿿])[AB]|(?<=[一-鿿]{2})退)$", re.IGNORECASE)
_NOT_TERM = re.compile(r"[^a-z0-9]")


def normalize(text: str) -> str:
    """和 Java 端 StockSearchQuery 一致：NFKC（全角转半角）、小写、去空白。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).lower())


def strip_markers(name: str) -> str:
    """去掉名称里的交易状态标记，只留公司简称：*ST国华 → 国华，退市泽达 → 泽达，万科A → 万科，埃夫特-U → 埃夫特。"""
    stripped = _SUFFIX.sub("", _PREFIX.sub("", unicodedata.normalize("NFKC", name).strip()))
    return stripped or name


def pinyin_terms(name: str) -> list[tuple[str, str]]:
    """一只股票的拼音搜索词：[(kind, term), ...]。只保留小写字母和数字。

    首字母少于 2 个字符的不生成（查询侧也要求至少 2 个字母）；全拼和首字母相同（名称全是字母）时只留全拼。
    """
    from pypinyin import Style, lazy_pinyin

    base = strip_markers(name)
    full = _NOT_TERM.sub("", normalize("".join(lazy_pinyin(base))))[:MAX_TERM]
    initials = _NOT_TERM.sub("", normalize("".join(lazy_pinyin(base, style=Style.FIRST_LETTER))))[:MAX_TERM]
    terms = []
    if len(full) >= 2:
        terms.append(("pinyin", full))
    if len(initials) >= 2 and initials != full:
        terms.append(("initials", initials))
    return terms


def parse_demo_stocks(sql: str) -> dict[str, str]:
    """从 afterMigrate.sql 里取出 stock_info 的 代码 → 名称。"""
    stocks: dict[str, str] = {}
    inside = False
    for line in sql.splitlines():
        if line.startswith("INSERT INTO stock_info "):
            inside = True
            continue
        if not inside:
            continue
        match = _STOCK_ROW.match(line.strip())
        if match is None:
            break
        stocks[match.group(1)] = match.group(2).replace("''", "'")
    if not stocks:
        raise ValueError("没有在演示数据里找到 stock_info 的插入语句")
    return stocks


def read_db_stocks(db_url: str, schema: str) -> dict[str, str]:
    import psycopg
    from psycopg import sql

    with psycopg.connect(db_url) as conn:
        rows = conn.execute(sql.SQL("SELECT stock_number, stock_name FROM {}.stock_info WHERE stock_name IS NOT NULL")
                            .format(sql.Identifier(schema))).fetchall()
    return {number: name for number, name in rows}


def load_aliases(path: Path, stocks: dict[str, str]) -> list[tuple[str, str]]:
    """读手工别名文件，返回 [(代码, 归一化后的别名), ...]。

    校验：代码必须在股票列表里；别名归一化后非空且不超长；同一个别名不能指向两只股票（搜索时分不出该排谁）。
    和股票名称完全相同的别名没有意义，也报错。
    """
    problems: list[str] = []
    seen: dict[str, str] = {}
    aliases: list[tuple[str, str]] = []
    with path.open(encoding="utf-8", newline="") as f:
        rows = csv.DictReader(line for line in f if line.strip() and not line.startswith("#"))
        if rows.fieldnames is None or rows.fieldnames[:2] != ["stock_number", "alias"]:
            raise ValueError(f"{path.name} 的表头必须以 stock_number,alias 开头")
        for row in rows:
            number, alias = (row["stock_number"] or "").strip(), normalize(row["alias"] or "")
            where = f"{number},{row['alias']}"
            if number not in stocks:
                problems.append(f"{where}：股票代码不在股票列表里")
            elif not alias:
                problems.append(f"{where}：别名为空")
            elif len(alias) > MAX_TERM:
                problems.append(f"{where}：别名超过 {MAX_TERM} 个字符")
            elif alias == normalize(stocks[number]):
                problems.append(f"{where}：别名和股票名称相同，不需要写")
            elif seen.get(alias, number) != number:
                problems.append(f"{where}：别名已经指向 {seen[alias]}")
            elif alias in seen:
                problems.append(f"{where}：重复的行")
            else:
                seen[alias] = number
                aliases.append((number, alias))
    if problems:
        raise ValueError("别名文件有问题：\n  " + "\n  ".join(problems))
    return aliases


def build_rows(stocks: dict[str, str], aliases: list[tuple[str, str]]) -> list[tuple[str, str, str]]:
    """全部搜索词：[(代码, kind, term), ...]，按代码、kind、term 排序，生成结果稳定。"""
    rows = {(number, kind, term) for number, name in stocks.items() for kind, term in pinyin_terms(name)}
    rows.update((number, "alias", alias) for number, alias in aliases)
    return sorted(rows)


def _q(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render(rows: list[tuple[str, str, str]]) -> str:
    out = [
        "-- 股票搜索词（别名、拼音全拼、拼音首字母）。由 db/gen_stock_search_terms.py 生成，不要手改：",
        "-- 改别名编辑 db/stock_aliases.csv，然后重新运行脚本。",
        "-- 要在 stock_info 写入之后执行：dev 启动时 Flyway 先执行 afterMigrate.sql，再按描述顺序执行带描述的回调（本文件）。",
        "-- JOIN 只是让库里没有的股票不触发外键错误；如果先于 stock_info 执行，一条也写不进去。可以重复执行。",
    ]
    for start in range(0, len(rows), ROWS_PER_INSERT):
        values = ",\n".join(f"({_q(n)}, {_q(k)}, {_q(t)})" for n, k, t in rows[start:start + ROWS_PER_INSERT])
        out.append(
            "INSERT INTO stock_search_term (stock_number, kind, term)\n"
            "SELECT v.stock_number, v.kind, v.term FROM (VALUES\n"
            f"{values}\n"
            ") AS v (stock_number, kind, term) JOIN stock_info s ON s.stock_number = v.stock_number\n"
            "ON CONFLICT DO NOTHING;")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成股票搜索词的种子 SQL")
    parser.add_argument("--db-url", help="从这个库的 stock_info 读股票列表（密码用 ~/.pgpass 或 PGPASSWORD，不要写在连接串里）；不传则读演示数据 afterMigrate.sql")
    parser.add_argument("--schema", default="biz", help="--db-url 时 stock_info 所在的 schema（默认 biz）")
    parser.add_argument("--aliases", type=Path, default=ALIASES, help="手工别名文件（默认 db/stock_aliases.csv）")
    parser.add_argument("--output", type=Path, default=OUT, help="输出的 SQL 文件")
    args = parser.parse_args(argv)
    try:
        stocks = (read_db_stocks(args.db_url, args.schema) if args.db_url
                  else parse_demo_stocks(DEMO_SQL.read_text(encoding="utf-8")))
        rows = build_rows(stocks, load_aliases(args.aliases, stocks))
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    args.output.write_text(render(rows), encoding="utf-8")
    counts = {kind: sum(1 for _, k, _ in rows if k == kind) for kind in ("alias", "pinyin", "initials")}
    print(f"{len(stocks)} 只股票，{len(rows)} 条搜索词（{counts}）→ {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
