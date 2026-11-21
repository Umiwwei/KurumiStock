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
股票改名后重新生成并执行，旧名称的拼音会被删掉；别名只增不删，从文件里去掉的别名要自己到库里删。
多音字读错时不要改生成结果：在 db/stock_aliases.csv 里给这只股票加一行正确的拼音（kind 写 pinyin 或 initials）。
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
    """从 afterMigrate.sql 里取出 stock_info 的 代码 → 名称。

    空行和注释跳过；读到 ON CONFLICT 或分号结束。中间有认不出来的行就报错，不能悄悄只读一部分股票。
    """
    stocks: dict[str, str] = {}
    inside = False
    for number, raw in enumerate(sql.splitlines(), start=1):
        line = raw.strip()
        if raw.startswith("INSERT INTO stock_info "):
            inside = True
            continue
        if not inside or not line or line.startswith("--"):
            continue
        if line.startswith("ON CONFLICT") or line == ";":
            break
        match = _STOCK_ROW.match(line.rstrip(";"))
        if match is None:
            raise ValueError(f"演示数据第 {number} 行不是 stock_info 的一行数据：{line[:60]}")
        stocks[match.group(1)] = match.group(2).replace("''", "'")
        if line.endswith(";"):
            break
    if not stocks:
        raise ValueError("没有在演示数据里找到 stock_info 的插入语句")
    return stocks


def read_db_stocks(db_url: str, schema: str) -> dict[str, str]:
    import psycopg
    from psycopg import sql

    try:
        with psycopg.connect(db_url, connect_timeout=10) as conn:
            rows = conn.execute(
                sql.SQL("SELECT stock_number, stock_name FROM {}.stock_info WHERE stock_name IS NOT NULL")
                .format(sql.Identifier(schema))).fetchall()
    except psycopg.Error as e:
        # 只报异常类型：异常消息里可能带连接串
        raise ValueError(f"读取 {schema}.stock_info 失败（{type(e).__name__}），检查 --db-url 和 --schema") from None
    return {number: name for number, name in rows}


def load_aliases(path: Path, stocks: dict[str, str]) -> list[tuple[str, str, str]]:
    """读手工维护的搜索词文件，返回 [(代码, kind, 归一化后的词), ...]。kind 留空是 alias。

    校验：代码必须在股票列表里；词归一化后非空且不超长；kind 只能是 alias / pinyin / initials。
    别名（alias）还要求：不能和股票名称相同（没有意义）；同一个别名不能指向两只股票（别名完全相等时排在最前，
    指向两只就分不出该排谁）。拼音更正（pinyin / initials）允许和别的股票重复，首字母本来就会重复。
    """
    problems: list[str] = []
    owner: dict[str, str] = {}
    seen: set[tuple[str, str, str]] = set()
    terms: list[tuple[str, str, str]] = []
    with path.open(encoding="utf-8", newline="") as f:
        rows = csv.DictReader(line for line in f if line.strip() and not line.startswith("#"))
        if rows.fieldnames is None or rows.fieldnames[:3] != ["stock_number", "term", "kind"]:
            raise ValueError(f"{path.name} 的表头必须以 stock_number,term,kind 开头")
        for row in rows:
            number, term = (row["stock_number"] or "").strip(), normalize(row["term"] or "")
            kind = (row["kind"] or "").strip() or "alias"
            where = f"{number},{row['term']}"
            if number not in stocks:
                problems.append(f"{where}：股票代码不在股票列表里")
            elif kind not in ("alias", "pinyin", "initials"):
                problems.append(f"{where}：kind 只能是 alias、pinyin、initials 或留空")
            elif not term:
                problems.append(f"{where}：词为空")
            elif len(term) > MAX_TERM:
                problems.append(f"{where}：超过 {MAX_TERM} 个字符")
            elif kind != "alias" and _NOT_TERM.search(term):
                problems.append(f"{where}：拼音只能有小写字母和数字")
            elif (number, kind, term) in seen:
                problems.append(f"{where}：重复的行")
            elif kind == "alias" and term == normalize(stocks[number]):
                problems.append(f"{where}：别名和股票名称相同，不需要写")
            elif kind == "alias" and owner.get(term, number) != number:
                problems.append(f"{where}：别名已经指向 {owner[term]}")
            else:
                if kind == "alias":
                    owner[term] = number
                seen.add((number, kind, term))
                terms.append((number, kind, term))
    if problems:
        raise ValueError("手工搜索词文件有问题：\n  " + "\n  ".join(problems))
    return terms


def build_rows(stocks: dict[str, str], manual: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """全部搜索词：[(代码, kind, term), ...]，按代码、kind、term 排序，生成结果稳定。"""
    rows = {(number, kind, term) for number, name in stocks.items() for kind, term in pinyin_terms(name)}
    rows.update(manual)
    return sorted(rows)


def _q(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render(rows: list[tuple[str, str, str]]) -> str:
    """生成种子 SQL：先装进临时表，删掉过期的拼音，再写入。

    拼音和首字母完全由股票名称决定，所以股票改名后旧的要删掉：只删「这次生成覆盖到的股票」里
    不在新结果中的 pinyin / initials。别名是手工数据，只增不删（从文件里去掉的别名要自己到库里删）。
    """
    out = [
        "-- 股票搜索词（别名、拼音全拼、拼音首字母）。由 db/gen_stock_search_terms.py 生成，不要手改：",
        "-- 改别名编辑 db/stock_aliases.csv，然后重新运行脚本。",
        "-- 要在 stock_info 写入之后执行：dev 启动时 Flyway 先执行 afterMigrate.sql，再按描述顺序执行带描述的回调（本文件）。",
        "-- JOIN 只是让库里没有的股票不触发外键错误；如果先于 stock_info 执行，一条也写不进去。可以重复执行。",
        "DROP TABLE IF EXISTS pg_temp.stock_search_term_seed;",
        "CREATE TEMP TABLE stock_search_term_seed (stock_number VARCHAR(16), kind VARCHAR(16), term VARCHAR(64));",
    ]
    for start in range(0, len(rows), ROWS_PER_INSERT):
        values = ",\n".join(f"({_q(n)}, {_q(k)}, {_q(t)})" for n, k, t in rows[start:start + ROWS_PER_INSERT])
        out.append(f"INSERT INTO stock_search_term_seed (stock_number, kind, term) VALUES\n{values};")
    out += [
        "-- 股票改名后，旧名称的拼音不在这次的结果里，删掉；别名不动",
        "DELETE FROM stock_search_term t\n"
        "WHERE t.kind IN ('pinyin', 'initials')\n"
        "  AND t.stock_number IN (SELECT stock_number FROM stock_search_term_seed)\n"
        "  AND NOT EXISTS (SELECT 1 FROM stock_search_term_seed v\n"
        "                  WHERE v.stock_number = t.stock_number AND v.kind = t.kind AND v.term = t.term);",
        "INSERT INTO stock_search_term (stock_number, kind, term)\n"
        "SELECT v.stock_number, v.kind, v.term\n"
        "FROM stock_search_term_seed v JOIN stock_info s ON s.stock_number = v.stock_number\n"
        "ON CONFLICT DO NOTHING;",
        "DROP TABLE pg_temp.stock_search_term_seed;",
    ]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成股票搜索词的种子 SQL")
    parser.add_argument("--db-url", help="从这个库的 stock_info 读股票列表（密码用 ~/.pgpass 或 PGPASSWORD，不要写在连接串里）；不传则读演示数据 afterMigrate.sql")
    parser.add_argument("--schema", default="biz", help="--db-url 时 stock_info 所在的 schema（默认 biz）")
    parser.add_argument("--aliases", type=Path, default=ALIASES, help="手工维护的别名和拼音更正（默认 db/stock_aliases.csv）")
    parser.add_argument("--output", type=Path, default=OUT, help="输出的 SQL 文件")
    args = parser.parse_args(argv)
    try:
        stocks = (read_db_stocks(args.db_url, args.schema) if args.db_url
                  else parse_demo_stocks(DEMO_SQL.read_text(encoding="utf-8")))
        rows = build_rows(stocks, load_aliases(args.aliases, stocks))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(render(rows), encoding="utf-8")
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    except OSError as e:
        print(f"读写文件失败：{e}", file=sys.stderr)
        return 1
    counts = {kind: sum(1 for _, k, _ in rows if k == kind) for kind in ("alias", "pinyin", "initials")}
    print(f"{len(stocks)} 只股票，{len(rows)} 条搜索词（{counts}）→ {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
