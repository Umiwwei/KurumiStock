package com.xinwei.kurumistock.agent;

import java.text.Normalizer;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 归一化后的股票搜索词。规则和 stock_search_term.term 入库时一致：NFKC（全角转半角）、小写、去空白。
 *
 * @param text    归一化后的完整查询词，和名称、别名、拼音比较
 * @param code    查询词是股票代码（可带市场前后缀，如 sh600519、600519.SH）时的纯数字部分，否则为 null
 * @param letters 查询词是否是 2 个以上的纯英文字母：只有这种情况才按拼音、首字母匹配（单个字母会召回一大片）
 */
public record StockSearchQuery(String text, String code, boolean letters) {

    private static final Pattern WHITESPACE = Pattern.compile("\\s+");
    private static final Pattern CODE = Pattern.compile("(?:sh|sz|bj)?(\\d{1,6})(?:\\.(?:sh|ss|sz|bj))?");
    private static final Pattern LETTERS = Pattern.compile("[a-z]{2,}");

    public static StockSearchQuery parse(String raw) {
        String text = WHITESPACE.matcher(Normalizer.normalize(raw, Normalizer.Form.NFKC).toLowerCase(Locale.ROOT))
                .replaceAll("");
        Matcher code = CODE.matcher(text);
        return new StockSearchQuery(text, code.matches() ? code.group(1) : null, LETTERS.matcher(text).matches());
    }
}
