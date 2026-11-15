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

    def test_missing_block_is_an_error(self):
        with self.assertRaises(ValueError):
            gen.parse_demo_stocks("SELECT 1;")


class AliasesTest(unittest.TestCase):
    STOCKS = {"600519": "贵州茅台", "300750": "宁德时代"}

    def load(self, body: str):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "aliases.csv"
            path.write_text("# 注释\nstock_number,alias,note\n" + body, encoding="utf-8")
            return gen.load_aliases(path, self.STOCKS)

    def test_aliases_are_normalized(self):
        self.assertEqual(self.load("600519,茅 台,\n300750,ＣＡＴＬ,英文简称\n"), [("600519", "茅台"), ("300750", "catl")])

    def test_rejects_unknown_code_duplicate_and_conflict(self):
        for body, message in [
            ("999999,不存在,\n", "不在股票列表里"),
            ("600519,王,\n300750,王,\n", "已经指向 600519"),
            ("600519,茅台,\n600519,茅台,\n", "重复的行"),
            ("600519,贵州茅台,\n", "和股票名称相同"),
            ("600519, ,\n", "别名为空"),
        ]:
            with self.assertRaises(ValueError) as ctx:
                self.load(body)
            self.assertIn(message, str(ctx.exception), body)


class RenderTest(unittest.TestCase):
    def test_rows_are_sorted_and_sql_is_idempotent_and_fk_safe(self):
        rows = gen.build_rows({"600519": "贵州茅台", "000001": "平安银行"}, [("600519", "茅台")])
        self.assertEqual(rows, sorted(rows))
        self.assertIn(("600519", "alias", "茅台"), rows)
        sql = gen.render(rows)
        self.assertIn("('600519', 'alias', '茅台')", sql)
        self.assertIn("JOIN stock_info s ON s.stock_number = v.stock_number", sql)
        self.assertIn("ON CONFLICT DO NOTHING;", sql)

    def test_quotes_are_escaped(self):
        self.assertIn("'o''k'", gen.render([("600519", "alias", "o'k")]))


if __name__ == "__main__":
    unittest.main()
