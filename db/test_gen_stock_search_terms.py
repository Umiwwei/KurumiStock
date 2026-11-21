"""db/gen_stock_search_terms.py 的单测。

    uv run --with pypinyin==0.55.0 python3 -m unittest discover -s db -v
"""
import tempfile
import unittest
from pathlib import Path

import gen_stock_search_terms as gen


class NormalizeTest(unittest.TestCase):
    def test_nfkc_lowercase_and_whitespace(self):
        self.assertEqual(gen.normalize("ＴＣＬ 科技　"), "tcl科技")

    def test_strip_markers(self):
        cases = {"*ST国华": "国华", "ST三圣": "三圣", "C佳驰": "佳驰", "万科A": "万科", "埃夫特-U": "埃夫特",
                 "奥比中光-UW": "奥比中光", "退市泽达": "泽达", "PT水仙": "水仙", "左江退": "左江",
                 "进退": "进退", "TCL科技": "TCL科技", "贵州茅台": "贵州茅台", "ST": "ST"}
        for name, expected in cases.items():
            self.assertEqual(gen.strip_markers(name), expected, name)


class PinyinTest(unittest.TestCase):
    def test_full_pinyin_and_initials(self):
        self.assertEqual(gen.pinyin_terms("贵州茅台"), [("pinyin", "guizhoumaotai"), ("initials", "gzmt")])

    def test_polyphones_in_common_words(self):
        self.assertEqual(gen.pinyin_terms("招商银行")[0], ("pinyin", "zhaoshangyinhang"))
        self.assertEqual(gen.pinyin_terms("重庆啤酒")[0], ("pinyin", "chongqingpijiu"))
        self.assertEqual(gen.pinyin_terms("长城汽车")[0], ("pinyin", "changchengqiche"))

    def test_markers_and_latin_letters(self):
        self.assertEqual(gen.pinyin_terms("*ST国华"), [("pinyin", "guohua"), ("initials", "gh")])
        self.assertEqual(gen.pinyin_terms("埃夫特-U"), [("pinyin", "aifute"), ("initials", "aft")])
        self.assertEqual(gen.pinyin_terms("TCL科技"), [("pinyin", "tclkeji"), ("initials", "tclkj")])

    def test_terms_only_contain_lowercase_letters_and_digits(self):
        for name in ["三六零", "XD中国平", "万科A", "中国银行"]:
            for _, term in gen.pinyin_terms(name):
                self.assertRegex(term, r"^[a-z0-9]{2,}$")


class DemoStocksTest(unittest.TestCase):
    def test_parses_only_the_stock_info_block(self):
        sql = ("INSERT INTO news (news_id) VALUES\n(1)\nON CONFLICT DO NOTHING;\n"
               "INSERT INTO stock_info (stock_number, stock_name, exchange_place) VALUES\n"
               "('600519', '贵州茅台', '上海证券交易所'),\n('000001', '平安银行', '深圳证券交易所')\n"
               "ON CONFLICT (stock_number) DO NOTHING;\n('999999', '不该读到', 'x'),\n")
        self.assertEqual(gen.parse_demo_stocks(sql), {"600519": "贵州茅台", "000001": "平安银行"})

    def test_blank_lines_and_comments_are_skipped(self):
        sql = ("INSERT INTO stock_info (stock_number, stock_name, exchange_place) VALUES\n"
               "('600519', '贵州茅台', '上海证券交易所'),\n\n-- 注释\n('000001', '平安银行', '深圳证券交易所');\n"
               "('999999', '不该读到', 'x'),\n")
        self.assertEqual(gen.parse_demo_stocks(sql), {"600519": "贵州茅台", "000001": "平安银行"})

    def test_unrecognized_row_is_an_error_instead_of_a_silent_stop(self):
        sql = ("INSERT INTO stock_info (stock_number, stock_name, exchange_place) VALUES\n"
               "('600519', '贵州茅台', '上海证券交易所'),\n('60051', '代码不是六位', 'x'),\n"
               "('000001', '平安银行', '深圳证券交易所')\nON CONFLICT (stock_number) DO NOTHING;\n")
        with self.assertRaises(ValueError) as ctx:
            gen.parse_demo_stocks(sql)
        self.assertIn("第 3 行", str(ctx.exception))

    def test_missing_block_is_an_error(self):
        with self.assertRaises(ValueError):
            gen.parse_demo_stocks("SELECT 1;")


class AliasesTest(unittest.TestCase):
    STOCKS = {"600519": "贵州茅台", "300750": "宁德时代"}

    def load(self, body: str):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "aliases.csv"
            path.write_text("# 注释\nstock_number,term,kind,note\n" + body, encoding="utf-8")
            return gen.load_aliases(path, self.STOCKS)

    def test_terms_are_normalized_and_kind_defaults_to_alias(self):
        self.assertEqual(self.load("600519,茅 台,,\n300750,ＣＡＴＬ,,英文简称\n"),
                         [("600519", "alias", "茅台"), ("300750", "alias", "catl")])

    def test_pinyin_corrections_keep_their_kind_and_may_repeat_across_stocks(self):
        self.assertEqual(self.load("600519,gzmt,initials,\n300750,gzmt,initials,\n300750,NingDe,pinyin,\n"),
                         [("600519", "initials", "gzmt"), ("300750", "initials", "gzmt"), ("300750", "pinyin", "ningde")])

    def test_rejects_bad_rows(self):
        for body, message in [
            ("999999,不存在,,\n", "不在股票列表里"),
            ("600519,王,,\n300750,王,,\n", "已经指向 600519"),
            ("600519,茅台,,\n600519,茅台,alias,\n", "重复的行"),
            ("600519,贵州茅台,,\n", "和股票名称相同"),
            ("600519, ,,\n", "词为空"),
            ("600519,茅台,nickname,\n", "kind 只能是"),
            ("600519,茅台,pinyin,\n", "拼音只能有小写字母和数字"),
        ]:
            with self.assertRaises(ValueError) as ctx:
                self.load(body)
            self.assertIn(message, str(ctx.exception), body)

    def test_old_header_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "aliases.csv"
            path.write_text("stock_number,alias,note\n600519,茅台,\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                gen.load_aliases(path, self.STOCKS)


class MainTest(unittest.TestCase):
    def test_missing_alias_file_returns_1_without_traceback(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(gen.main(["--aliases", str(Path(d) / "missing.csv"), "--output", str(Path(d) / "out.sql")]), 1)
            self.assertFalse((Path(d) / "out.sql").exists())

    def test_writes_into_a_new_directory(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "new" / "dir" / "out.sql"
            self.assertEqual(gen.main(["--output", str(out)]), 0)
            self.assertIn("INSERT INTO stock_search_term (", out.read_text(encoding="utf-8"))


class RenderTest(unittest.TestCase):
    def test_rows_are_sorted(self):
        rows = gen.build_rows({"600519": "贵州茅台", "000001": "平安银行"}, [("600519", "alias", "茅台")])
        self.assertEqual(rows, sorted(rows))
        self.assertIn(("600519", "alias", "茅台"), rows)

    def test_sql_is_rerunnable_fk_safe_and_removes_stale_pinyin_only(self):
        sql = gen.render([("600519", "alias", "茅台"), ("600519", "pinyin", "guizhoumaotai")])
        self.assertIn("('600519', 'alias', '茅台')", sql)
        self.assertIn("JOIN stock_info s ON s.stock_number = v.stock_number", sql)
        self.assertIn("ON CONFLICT DO NOTHING;", sql)
        # 过期数据只删拼音，而且只在这次覆盖到的股票范围内；删除在写入之前
        delete = sql[sql.index("DELETE FROM stock_search_term"):sql.index("INSERT INTO stock_search_term (")]
        self.assertIn("t.kind IN ('pinyin', 'initials')", delete)
        self.assertIn("t.stock_number IN (SELECT stock_number FROM stock_search_term_seed)", delete)
        self.assertNotIn("'alias'", delete)

    def test_quotes_are_escaped(self):
        self.assertIn("'o''k'", gen.render([("600519", "alias", "o'k")]))


if __name__ == "__main__":
    unittest.main()
