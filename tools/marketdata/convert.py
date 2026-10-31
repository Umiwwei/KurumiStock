"""把各家行情数据转换成回放用的规范化逐笔文件，或统计一个规范化文件的数据特征。

规范化格式见 docs/database.md「行情（tick）」：
    ts,symbol,seq,price,size,side
只用标准库，Python 3.10+。用法：

    # Binance 现货逐笔（data.binance.vision 的 zip 或解压后的 csv），多个文件按时间合并成一个
    python3 tools/marketdata/convert.py binance-trades BTCUSDT-trades-2026-10-27.zip ETHUSDT-trades-2026-10-27.zip -o ticks.csv.gz
    python3 tools/marketdata/convert.py binance-aggtrades BTCUSDT-aggTrades-2026-10-27.zip -o ticks.csv.gz

    # Databento trades（CSV 编码，需要 symbol 列）
    python3 tools/marketdata/convert.py databento-trades xnas-itch-20261027.trades.csv -o ticks.csv.gz

    # 统计：笔数、股票数、时间跨度、每秒笔数分布、最活跃的股票
    python3 tools/marketdata/convert.py describe ticks.csv.gz
"""
from __future__ import annotations

import argparse
import csv
import gzip
import heapq
import io
import os
import sys
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Iterable, Iterator, TextIO

HEADER = ["ts", "symbol", "seq", "price", "size", "side"]
MAX_SCALE = 8  # 与 market_tick 的 NUMERIC(20,8) / NUMERIC(24,8) 一致
DATABENTO_UNDEF_PRICE = 9223372036854775807  # INT64_MAX，表示没有价格
DATABENTO_SIDES = {"B": "B", "A": "S", "N": ""}  # 成交的 side 是主动方：A 是卖方主动，B 是买方主动


class ConvertError(Exception):
    pass


@dataclass(frozen=True, order=True)
class Tick:
    ts_ns: int  # 第一个字段，按时间排序、合并
    symbol: str
    seq: int
    price: str
    size: str
    side: str  # "B"、"S" 或 ""

    def row(self) -> list[str]:
        return [format_ts(self.ts_ns), self.symbol, str(self.seq), self.price, self.size, self.side]


@dataclass
class Skipped:
    count: int = 0


# ---------------------------------------------------------------- 通用


def format_ts(ts_ns: int) -> str:
    seconds, nanos = divmod(ts_ns, 1_000_000_000)
    base = datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    frac = f"{nanos:09d}".rstrip("0")
    return f"{base}.{frac}Z" if frac else f"{base}Z"


def parse_iso_ns(text: str) -> int:
    """ISO-8601 UTC 时间转纳秒，保留到纳秒（datetime 只到微秒，小数部分单独解析）。"""
    t = text.strip().replace(" ", "T", 1).removesuffix("Z").removesuffix("+00:00")
    main, _, frac = t.partition(".")
    dt = datetime.strptime(main, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    if frac and (not frac.isdigit() or len(frac) > 9):
        raise ValueError(f"时间不合法或超过纳秒精度：{text!r}")
    return int(dt.timestamp()) * 1_000_000_000 + int((frac + "000000000")[:9])


def decimal_text(text: str, what: str) -> str:
    """校验为正数且不超过 8 位小数，去掉多余的 0。"""
    try:
        d = Decimal(text.strip())
    except InvalidOperation:
        raise ConvertError(f"{what} 不是数字：{text!r}") from None
    if not d.is_finite() or d <= 0:
        raise ConvertError(f"{what} 必须大于 0：{text!r}")
    d = d.normalize()
    if d.as_tuple().exponent < -MAX_SCALE:
        raise ConvertError(f"{what} 超过 {MAX_SCALE} 位小数：{text!r}")
    return format(d, "f")


def open_text(path: Path) -> TextIO:
    """读 .zip（取里面唯一的 csv）、.gz 或普通文本。用 utf-8-sig：带 BOM 的文件，首行不会被误当成表头跳过。"""
    if path.suffix == ".zip":
        archive = zipfile.ZipFile(path)
        names = [n for n in archive.namelist() if n.endswith(".csv")]
        if len(names) != 1:
            raise ConvertError(f"{path}: zip 里应该正好有一个 csv，实际 {names}")
        return io.TextIOWrapper(archive.open(names[0]), encoding="utf-8-sig", newline="")
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8-sig", newline="")
    return path.open(encoding="utf-8-sig", newline="")


def open_output(path: Path, gz: bool) -> TextIO:
    if gz:
        return gzip.open(path, "wt", encoding="utf-8", newline="")
    return path.open("w", encoding="utf-8", newline="")


def checked_order(ticks: Iterable[Tick], name: str) -> Iterator[Tick]:
    """逐个透传，同时检查时间非递减（回放和多文件合并都依赖这一点）。"""
    previous = None
    for i, tick in enumerate(ticks, 1):
        if previous is not None and tick.ts_ns < previous:
            raise ConvertError(f"{name}: 第 {i} 条记录的时间 {format_ts(tick.ts_ns)} 早于上一条，文件没有按时间排序")
        previous = tick.ts_ns
        yield tick


# ---------------------------------------------------------------- Binance


def binance_time_ns(value: str) -> int:
    """2025 年起现货数据的时间是微秒，之前是毫秒；按数量级区分（毫秒在 1e14 以下要到 5138 年）。"""
    t = int(value)
    return t * 1_000 if t >= 10**14 else t * 1_000_000


def binance_symbol(path: Path, symbol: str | None) -> str:
    if symbol:
        return symbol
    # BTCUSDT-trades-2026-10-27.zip、BTCUSDT-aggTrades-2026-10.zip
    head = path.name.split("-", 1)[0]
    if not head or head == path.name:
        raise ConvertError(f"{path}: 无法从文件名推断 symbol，请用 --symbol 指定")
    return head


def read_binance(path: Path, symbol: str | None, aggregated: bool, skipped: Skipped) -> Iterator[Tick]:
    """
    trades：id, price, qty, quote_qty, time, is_buyer_maker, is_best_match
    aggTrades：agg_id, price, qty, first_id, last_id, time, is_buyer_maker, is_best_match
    is_buyer_maker 为 true 表示买方挂单、卖方主动成交，所以主动方是 S。
    """
    sym = binance_symbol(path, symbol)
    time_col, maker_col = (5, 6) if aggregated else (4, 5)
    columns = maker_col + 1  # 最后一列 is_best_match 用不到，缺了也能转
    with open_text(path) as f:
        for line_no, row in enumerate(csv.reader(f), 1):
            if not row:
                continue
            if line_no == 1 and not row[0].strip().isdigit():
                continue  # 有的文件带表头
            if len(row) < columns:
                raise ConvertError(f"{path}:{line_no}: 应有 {columns} 列，实际 {len(row)} 列")
            try:
                if Decimal(row[2]) == 0:
                    skipped.count += 1  # 数量为 0 的记录没有意义
                    continue
                price = decimal_text(row[1], "price")
                size = decimal_text(row[2], "qty")
                ts = binance_time_ns(row[time_col])
                seq = int(row[0])
            except InvalidOperation:
                raise ConvertError(f"{path}:{line_no}: qty 不是数字：{row[2]!r}") from None
            except ConvertError as e:
                raise ConvertError(f"{path}:{line_no}: {e}") from None
            except ValueError:
                raise ConvertError(f"{path}:{line_no}: 时间或编号不是整数：{row}") from None
            maker = row[maker_col].strip().lower()
            if maker not in ("true", "false"):
                raise ConvertError(f"{path}:{line_no}: is_buyer_maker 应为 true/false：{row[maker_col]!r}")
            yield Tick(ts, sym, seq, price, size, "S" if maker == "true" else "B")


# ---------------------------------------------------------------- Databento


def databento_ts(value: str) -> int:
    v = value.strip()
    return int(v) if v.isdigit() else parse_iso_ns(v)


def databento_price(value: str) -> str | None:
    """pretty_px 输出的是小数；否则是 1e-9 的定点整数。没有价格时返回 None。"""
    v = value.strip()
    if v == "" or v == str(DATABENTO_UNDEF_PRICE):
        return None
    if "." not in v and v.lstrip("-").isdigit():
        return decimal_text(str(Decimal(int(v)).scaleb(-9)), "price")
    return decimal_text(v, "price")


def read_databento(path: Path, ts_field: str, skipped: Skipped) -> Iterator[Tick]:
    """
    Databento trades schema 的 CSV 编码：需要 ts_recv/ts_event、publisher_id、price、size、side、sequence、symbol 列
    （symbol 列需要下载时打开 map_symbols）。seq 取 publisher_id << 32 | sequence：sequence 是各交易所自己的序号，
    同一只股票在不同交易所可能撞号。
    """
    with open_text(path) as f:
        reader = csv.DictReader(f)
        required = {ts_field, "publisher_id", "price", "size", "side", "sequence", "symbol"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ConvertError(f"{path}: 缺少列 {sorted(missing)}（symbol 列要在下载时打开 map_symbols）")
        for row in reader:
            line_no = reader.line_num
            try:
                if any(row[k] is None for k in required):
                    raise ConvertError(f"列数不足，应有 {len(reader.fieldnames)} 列")
                price = databento_price(row["price"])
                size_value = Decimal(row["size"])
                if price is None or size_value <= 0:
                    skipped.count += 1
                    continue
                side = DATABENTO_SIDES.get(row["side"].strip())
                if side is None:
                    raise ConvertError(f"side 应为 A/B/N：{row['side']!r}")
                seq = (int(row["publisher_id"]) << 32) | int(row["sequence"])
                yield Tick(databento_ts(row[ts_field]), row["symbol"].strip(), seq, price,
                           decimal_text(row["size"], "size"), side)
            except (ConvertError, ValueError, InvalidOperation) as e:
                raise ConvertError(f"{path}:{line_no}: {e}") from None


# ---------------------------------------------------------------- 输出与统计


def write_ticks(ticks: Iterable[Tick], out: TextIO) -> int:
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADER)
    n = 0
    for tick in ticks:
        writer.writerow(tick.row())
        n += 1
    return n


@dataclass
class Description:
    ticks: int
    symbols: int
    first: str
    last: str
    span_seconds: float
    mean_per_second: float
    p50_per_second: int
    p99_per_second: int
    max_per_second: int
    busiest_second: str
    top_symbols: list[tuple[str, int]]


def describe(rows: Iterable[list[str]], top: int = 10) -> Description:
    """统计规范化文件：每秒笔数只统计有成交的秒（休市时段不拉低分位数）。"""
    per_second: Counter[int] = Counter()
    per_symbol: Counter[str] = Counter()
    first = last = None
    n = 0
    for row in rows:
        try:
            ts = parse_iso_ns(row[0])
            symbol = row[1]
        except (ValueError, IndexError):
            raise ConvertError(f"第 {n + 1} 条记录格式不对：{row}") from None
        first = ts if first is None else first
        last = ts
        per_second[ts // 1_000_000_000] += 1
        per_symbol[symbol] += 1
        n += 1
    if n == 0:
        raise ConvertError("文件里没有成交")
    counts = sorted(per_second.values())
    busiest, peak = per_second.most_common(1)[0]
    span = (last - first) / 1e9
    return Description(
        ticks=n,
        symbols=len(per_symbol),
        first=format_ts(first),
        last=format_ts(last),
        span_seconds=span,
        mean_per_second=n / max(span, 1.0),
        p50_per_second=counts[len(counts) // 2],
        p99_per_second=counts[-(-len(counts) * 99 // 100) - 1],  # nearest-rank：第 ceil(0.99n) 个
        max_per_second=peak,
        busiest_second=format_ts(busiest * 1_000_000_000),
        top_symbols=per_symbol.most_common(top),
    )


def read_normalized(path: Path) -> Iterator[list[str]]:
    with open_text(path) as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header != HEADER:
            raise ConvertError(f"{path}: 表头应为 {','.join(HEADER)}，实际 {header}")
        yield from (row for row in reader if row)


# ---------------------------------------------------------------- 命令行


def convert(paths: list[Path], open_one: Callable[[Path, Skipped], Iterator[Tick]], output: Path) -> tuple[int, int]:
    skipped = Skipped()
    streams = [checked_order(open_one(p, skipped), str(p)) for p in paths]
    merged = streams[0] if len(streams) == 1 else heapq.merge(*streams)
    # 先写临时文件，成功后再换名：转换中途失败时不留半截文件，也不毁掉同名的旧文件
    tmp = output.with_name(output.name + ".tmp")
    try:
        with open_output(tmp, output.suffix == ".gz") as out:
            n = write_ticks(merged, out)
        os.replace(tmp, output)
    finally:
        tmp.unlink(missing_ok=True)
    return n, skipped.count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("binance-trades", "Binance 现货 trades"), ("binance-aggtrades", "Binance 现货 aggTrades"),
                            ("databento-trades", "Databento trades（CSV 编码）")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("inputs", nargs="+", type=Path)
        p.add_argument("-o", "--output", type=Path, required=True, help="输出文件，.csv 或 .csv.gz")
        if name.startswith("binance"):
            p.add_argument("--symbol", help="只有一个输入文件时可用；默认从文件名推断")
        else:
            p.add_argument("--ts", choices=("recv", "event"), default="recv",
                           help="用哪个时间：recv 是 Databento 收到的时间，文件按它排序（默认）；event 是交易所时间，可能乱序")
    d = sub.add_parser("describe", help="统计规范化文件的数据特征")
    d.add_argument("input", type=Path)
    d.add_argument("--top", type=int, default=10)
    args = parser.parse_args(argv)

    try:
        if args.command == "describe":
            r = describe(read_normalized(args.input), args.top)
            print(f"成交      {r.ticks:,} 笔，{r.symbols:,} 个 symbol")
            print(f"时间      {r.first} ~ {r.last}（{r.span_seconds:,.0f} 秒）")
            print(f"每秒笔数  平均 {r.mean_per_second:,.1f}，有成交的秒里 p50 {r.p50_per_second:,}、p99 {r.p99_per_second:,}、"
                  f"最高 {r.max_per_second:,}（{r.busiest_second}）")
            print("最活跃    " + "，".join(f"{s} {c:,}" for s, c in r.top_symbols))
            return 0

        if args.command.startswith("binance"):
            if args.symbol and len(args.inputs) > 1:
                raise ConvertError("--symbol 只能用于单个输入文件")
            aggregated = args.command == "binance-aggtrades"
            reader = lambda p, s: read_binance(p, args.symbol, aggregated, s)  # noqa: E731
        else:
            ts_field = "ts_recv" if args.ts == "recv" else "ts_event"
            reader = lambda p, s: read_databento(p, ts_field, s)  # noqa: E731
        n, skipped = convert(args.inputs, reader, args.output)
        print(f"写入 {n:,} 笔到 {args.output}" + (f"，跳过 {skipped:,} 条没有价格或数量的记录" if skipped else ""))
        return 0
    except (ConvertError, OSError, zipfile.BadZipFile, csv.Error, UnicodeDecodeError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
