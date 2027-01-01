"""convert.py 的测试：python3 -m unittest discover -s tools/marketdata"""
import gzip
import io
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import convert


class ConvertTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name: str, text: str) -> Path:
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def zipped(self, name: str, text: str) -> Path:
        path = self.dir / name
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(name.removesuffix(".zip") + ".csv", text)
        return path

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = convert.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def lines(self, path: Path) -> list[str]:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8") as f:
            return f.read().splitlines()

    # ------------------------------------------------------------ Binance

    def test_binance_trades_milliseconds_and_microseconds(self):
        # 2024 年的文件是毫秒，2025 年起是微秒；is_buyer_maker=True 表示卖方主动
        src = self.zipped("BTCUSDT-trades-2026-10-27.zip",
                          "1,67321.12000000,0.00100000,67.32,1730000000123,True,True\n"
                          "2,67321.13000000,0.50000000,33660.56,1730000000123456,False,True\n")
        out = self.dir / "out.csv.gz"
        code, stdout, _ = self.run_cli("binance-trades", src, "-o", out)

        self.assertEqual(code, 0, stdout)
        self.assertEqual(self.lines(out), [
            "ts,symbol,seq,price,size,side",
            "2024-10-27T03:33:20.123Z,BTCUSDT,1,67321.12,0.001,S",
            "2024-10-27T03:33:20.123456Z,BTCUSDT,2,67321.13,0.5,B",
        ])

    def test_binance_aggtrades_with_header_and_zero_quantity_skipped(self):
        src = self.write("ETHUSDT-aggTrades-2026-10-27.csv",
                         "agg_trade_id,price,quantity,first_trade_id,last_trade_id,transact_time,is_buyer_maker,is_best_match\n"
                         "10,2500.5,1.25,100,102,1761523200000000,false,true\n"
                         "11,2500.6,0,103,103,1761523200000001,true,true\n")
        out = self.dir / "out.csv"
        code, stdout, _ = self.run_cli("binance-aggtrades", src, "-o", out)

        self.assertEqual(code, 0)
        self.assertIn("跳过 1", stdout)
        self.assertEqual(self.lines(out)[1:], ["2025-10-27T00:00:00Z,ETHUSDT,10,2500.5,1.25,B"])

    def test_multiple_files_are_merged_by_time(self):
        a = self.write("AAA-trades-x.csv", "1,1,1,1,1700000000001,true,true\n3,1,1,1,1700000000003,true,true\n")
        b = self.write("BBB-trades-x.csv", "7,2,1,2,1700000000002,false,true\n")
        out = self.dir / "merged.csv"
        self.assertEqual(self.run_cli("binance-trades", a, b, "-o", out)[0], 0)

        self.assertEqual([line.split(",")[1] for line in self.lines(out)[1:]], ["AAA", "BBB", "AAA"])

    def test_unsorted_input_is_rejected(self):
        src = self.write("AAA-trades-x.csv", "1,1,1,1,1700000000002,true,true\n2,1,1,1,1700000000001,true,true\n")
        code, _, err = self.run_cli("binance-trades", src, "-o", self.dir / "o.csv")
        self.assertEqual(code, 1)
        self.assertIn("没有按时间排序", err)

    def test_symbol_must_be_given_when_filename_has_none(self):
        src = self.write("trades.csv", "1,1,1,1,1700000000001,true,true\n")
        code, _, err = self.run_cli("binance-trades", src, "-o", self.dir / "o.csv")
        self.assertEqual(code, 1)
        self.assertIn("--symbol", err)

        self.assertEqual(self.run_cli("binance-trades", src, "--symbol", "XYZ", "-o", self.dir / "o.csv")[0], 0)

    # ------------------------------------------------------------ Databento

    def test_databento_raw_fixed_point_and_nanosecond_timestamps(self):
        src = self.write("trades.csv",
                         "ts_recv,ts_event,rtype,publisher_id,instrument_id,action,side,depth,price,size,flags,ts_in_delta,sequence,symbol\n"
                         "1761571800000000123,1761571799999999000,0,2,38,T,A,0,227500000000,100,0,0,5001,AAPL\n"
                         "1761571800000000500,1761571800000000400,0,3,38,T,B,0,227510000000,25,0,0,5001,AAPL\n"
                         "1761571800000000600,1761571800000000400,0,3,99,T,N,0,9223372036854775807,10,0,0,5002,MSFT\n")
        out = self.dir / "out.csv"
        code, stdout, _ = self.run_cli("databento-trades", src, "-o", out)

        self.assertEqual(code, 0)
        self.assertIn("跳过 1", stdout)  # 没有价格
        self.assertEqual(self.lines(out)[1:], [
            f"2025-10-27T13:30:00.000000123Z,AAPL,{(2 << 32) | 5001},227.5,100,S",
            # 同一个 sequence 在另一个交易所：publisher_id 不同，seq 不冲突
            f"2025-10-27T13:30:00.0000005Z,AAPL,{(3 << 32) | 5001},227.51,25,B",
        ])

    def test_databento_pretty_values_and_event_time(self):
        src = self.write("trades.csv",
                         "ts_recv,ts_event,publisher_id,side,price,size,sequence,symbol\n"
                         "2025-10-27T13:30:00.000000900Z,2025-10-27T13:30:00.000000100Z,2,N,227.500000000,100,1,AAPL\n")
        out = self.dir / "out.csv"
        self.assertEqual(self.run_cli("databento-trades", src, "--ts", "event", "-o", out)[0], 0)
        self.assertEqual(self.lines(out)[1:], [f"2025-10-27T13:30:00.0000001Z,AAPL,{(2 << 32) | 1},227.5,100,"])

    def test_databento_requires_symbol_column(self):
        src = self.write("trades.csv", "ts_recv,ts_event,publisher_id,side,price,size,sequence\n")
        code, _, err = self.run_cli("databento-trades", src, "-o", self.dir / "o.csv")
        self.assertEqual(code, 1)
        self.assertIn("map_symbols", err)

    def test_price_with_too_many_decimals_is_rejected(self):
        src = self.write("trades.csv",
                         "ts_recv,ts_event,publisher_id,side,price,size,sequence,symbol\n"
                         "2025-10-27T13:30:00Z,2025-10-27T13:30:00Z,2,N,1.123456789,1,1,AAPL\n")
        code, _, err = self.run_cli("databento-trades", src, "-o", self.dir / "o.csv")
        self.assertEqual(code, 1)
        self.assertIn("trades.csv:2", err)
        self.assertIn("8 位小数", err)

    # ------------------------------------------------------------ describe

    def test_describe(self):
        src = self.write("ticks.csv",
                         "ts,symbol,seq,price,size,side\n"
                         "2026-10-27T13:30:00.1Z,AAPL,1,1,1,B\n"
                         "2026-10-27T13:30:00.2Z,AAPL,2,1,1,B\n"
                         "2026-10-27T13:30:00.3Z,MSFT,3,1,1,\n"
                         "2026-10-27T13:30:10.1Z,AAPL,4,1,1,S\n")
        r = convert.describe(convert.read_normalized(src))

        self.assertEqual((r.ticks, r.symbols), (4, 2))
        self.assertEqual(r.max_per_second, 3)
        self.assertEqual(r.busiest_second, "2026-10-27T13:30:00Z")
        self.assertEqual(r.p50_per_second, 3)
        self.assertEqual(r.top_symbols[0], ("AAPL", 3))
        self.assertAlmostEqual(r.span_seconds, 10.0)

        code, stdout, _ = self.run_cli("describe", src)
        self.assertEqual(code, 0)
        self.assertIn("4 笔，2 个 symbol", stdout)

    def test_binance_without_is_best_match_column(self):
        src = self.write("AAA-trades-x.csv", "1,1,1,1,1700000000001,true\n")
        out = self.dir / "o.csv"
        self.assertEqual(self.run_cli("binance-trades", src, "-o", out)[0], 0)
        self.assertEqual(self.lines(out)[1:], ["2023-11-14T22:13:20.001Z,AAA,1,1,1,S"])

        short = self.write("BBB-trades-x.csv", "1,1,1,1,1700000000001\n")
        code, _, err = self.run_cli("binance-trades", short, "-o", out)
        self.assertEqual(code, 1)
        self.assertIn("应有 6 列", err)

    def test_utf8_bom_does_not_hide_first_row(self):
        src = self.dir / "AAA-trades-x.csv"
        src.write_bytes("\ufeff1,1,1,1,1700000000001,true,true\n".encode("utf-8"))
        out = self.dir / "o.csv"
        self.assertEqual(self.run_cli("binance-trades", src, "-o", out)[0], 0)
        self.assertEqual(len(self.lines(out)), 2)

    def test_failed_conversion_keeps_existing_output(self):
        out = self.write("o.csv", "old\n")
        src = self.write("AAA-trades-x.csv", "1,1,1,1,1700000000002,true,true\n2,1,1,1,1700000000001,true,true\n")
        self.assertEqual(self.run_cli("binance-trades", src, "-o", out)[0], 1)
        self.assertEqual(out.read_text(encoding="utf-8"), "old\n")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["AAA-trades-x.csv", "o.csv"])

    def test_describe_p99_is_nearest_rank(self):
        # 100 个有成交的秒：99 秒各 1 笔，1 秒 9 笔。p99 是第 99 个值，不是最大值
        rows = [[convert.format_ts(i * 1_000_000_000), "AAA", str(i), "1", "1", ""] for i in range(99)]
        rows += [[convert.format_ts(500 * 1_000_000_000 + j), "AAA", str(1000 + j), "1", "1", ""] for j in range(9)]
        r = convert.describe(rows)
        self.assertEqual((r.p99_per_second, r.max_per_second), (1, 9))

        one = convert.describe([["2026-10-27T13:30:00Z", "AAA", "1", "1", "1", ""]])
        self.assertEqual(one.p99_per_second, 1)

    def test_databento_short_row_reports_line(self):
        src = self.write("trades.csv",
                         "ts_recv,ts_event,publisher_id,side,price,size,sequence,symbol\n"
                         "2025-10-27T13:30:00Z,2025-10-27T13:30:00Z,2,N,1.5\n")
        code, _, err = self.run_cli("databento-trades", src, "-o", self.dir / "o.csv")
        self.assertEqual(code, 1)
        self.assertIn("trades.csv:2: 列数不足", err)

    def test_cli_reports_io_and_format_errors_without_traceback(self):
        code, _, err = self.run_cli("binance-trades", self.dir / "missing-trades-x.csv", "-o", self.dir / "o.csv")
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("错误："), err)

        bad_zip = self.write("AAA-trades-x.zip", "not a zip")
        self.assertEqual(self.run_cli("binance-trades", bad_zip, "-o", self.dir / "o.csv")[0], 1)

        bad_ts = self.write("ticks.csv", "ts,symbol,seq,price,size,side\nyesterday,AAA,1,1,1,B\n")
        code, _, err = self.run_cli("describe", bad_ts)
        self.assertEqual(code, 1)
        self.assertIn("第 1 条记录格式不对", err)

    def test_sub_nanosecond_timestamp_is_rejected(self):
        with self.assertRaises(ValueError):
            convert.parse_iso_ns("2026-10-27T13:30:00.0000000001Z")

    def test_format_ts_round_trips(self):
        for text in ("2026-10-27T13:30:00Z", "2026-10-27T13:30:00.5Z", "2026-10-27T13:30:00.000000001Z"):
            self.assertEqual(convert.format_ts(convert.parse_iso_ns(text)), text)

    def test_binance_empty_input_zip(self):
        # zip 空文件或没有 csv 时应报错
        empty_zip = self.dir / "empty.zip"
        with zipfile.ZipFile(empty_zip, "w") as z:
            pass
        code, _, err = self.run_cli("binance-trades", empty_zip, "-o", self.dir / "o.csv")
        self.assertEqual(code, 1)
        # 空 zip 无法推断 symbol，报错先于检查 csv 个数
        self.assertIn("symbol", err)

    def test_databento_invalid_side_is_rejected(self):
        src = self.write("trades.csv",
                         "ts_recv,ts_event,publisher_id,side,price,size,sequence,symbol\n"
                         "2025-10-27T13:30:00Z,2025-10-27T13:30:00Z,2,X,1.5,100,1,AAPL\n")
        code, _, err = self.run_cli("databento-trades", src, "-o", self.dir / "o.csv")
        self.assertEqual(code, 1)
        self.assertIn("side 应为 A/B/N", err)

    def test_binance_negative_or_zero_price_is_rejected(self):
        src = self.write("AAA-trades-x.csv",
                         "1,-1,1,1,1700000000001,true,true\n")
        code, _, err = self.run_cli("binance-trades", src, "-o", self.dir / "o.csv")
        self.assertEqual(code, 1)
        self.assertIn("必须大于 0", err)

    def test_databento_missing_required_columns(self):
        # 缺少必须列时应报错
        src = self.write("trades.csv", "ts_recv,ts_event,symbol\n")
        code, _, err = self.run_cli("databento-trades", src, "-o", self.dir / "o.csv")
        self.assertEqual(code, 1)
        self.assertIn("缺少列", err)


if __name__ == "__main__":
    unittest.main()
