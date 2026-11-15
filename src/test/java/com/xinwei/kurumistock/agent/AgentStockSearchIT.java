package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import static org.hamcrest.Matchers.contains;
import static org.hamcrest.Matchers.everyItem;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.is;
import static org.hamcrest.Matchers.nullValue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** search_stocks 的匹配档位和排序（docs/adr/0030-stock-search-terms-and-pg-trgm.md）。 */
class AgentStockSearchIT extends IntegrationTest {

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Value("${app.agent.service-token}") String serviceToken;

    MockMvc mvc;
    String token;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        token = data.delegate(tokenService.issue(data.newUser().getUserId(), "alice", false));
        // 其他测试类可能在同一个库里留下股票（外部 TEST_DB_URL 时），这里从空表开始；事务结束时回滚
        jdbc.update("DELETE FROM stock_info");

        stock("600519", "贵州茅台", "上海证券交易所", "guizhoumaotai", "gzmt");
        stock("300750", "宁德时代", "深圳证券交易所", "ningdeshidai", "ndsd");
        stock("600036", "招商银行", "上海证券交易所", "zhaoshangyinhang", "zsyh");
        stock("000001", "平安银行", "深圳证券交易所", "pinganyinhang", "payh");
        stock("601318", "中国平安", "上海证券交易所", "zhongguopingan", "zgpa");
        stock("000858", "五粮液", "深圳证券交易所", "wuliangye", "wly");
        stock("600000", "浦发银行", "上海证券交易所", "pufayinhang", "pfyh");
        stock("002594", "比亚迪", "深圳证券交易所", "biyadi", "byd");
        term("600519", "alias", "茅台");
        term("300750", "alias", "宁王");
        term("600036", "alias", "招行");
        term("002594", "alias", "迪王");
    }

    private void stock(String number, String name, String exchange, String pinyin, String initials) {
        data.stockInfo(number, name, exchange);
        term(number, "pinyin", pinyin);
        term(number, "initials", initials);
    }

    private void term(String number, String kind, String term) {
        jdbc.update("INSERT INTO stock_search_term (stock_number, kind, term) VALUES (?, ?, ?)", number, kind, term);
    }

    private ResultActions search(String q) throws Exception {
        return mvc.perform(get(AgentApi.PREFIX + "/stocks").param("q", q)
                        .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                        .header("Authorization", "Bearer " + token))
                .andExpect(status().isOk());
    }

    @Test
    void exactCodeComesFirstThenCodePrefix() throws Exception {
        search("600519")
                .andExpect(jsonPath("$.items[*].stockNumber", contains("600519")))
                .andExpect(jsonPath("$.items[0].stockName").value("贵州茅台"))
                .andExpect(jsonPath("$.items[0].exchange").value("上海证券交易所"))
                .andExpect(jsonPath("$.items[0].matchedBy").value("code"))
                .andExpect(jsonPath("$.items[0].matchedTerm").value(nullValue()));
        // 代码前缀：档内按代码排，和名称长度无关（五粮液比平安银行短，但代码靠后）
        search("000").andExpect(jsonPath("$.items[*].stockNumber", contains("000001", "000858")));
    }

    @Test
    void marketPrefixAndSuffixAreStripped() throws Exception {
        for (String q : new String[]{"600519.SH", "sh600519", "600519.ss", "ＳＨ６００５１９"}) {
            search(q).andExpect(jsonPath("$.items[*].stockNumber", contains("600519")))
                    .andExpect(jsonPath("$.items[0].matchedBy").value("code"));
        }
    }

    @Test
    void nameMatchesRankExactThenPrefixThenSubstring() throws Exception {
        // 「平安」：平安银行是前缀（第 3 档），中国平安是子串（第 4 档）
        search("平安")
                .andExpect(jsonPath("$.items[*].stockNumber", contains("000001", "601318")))
                .andExpect(jsonPath("$.items[*].matchedBy", contains("name", "name")));
        // 「银行」都是子串：同档按名称长度、代码
        search("银行").andExpect(jsonPath("$.items[*].stockNumber", contains("000001", "600000", "600036")));
        search("平安银行").andExpect(jsonPath("$.items[0].stockNumber").value("000001"));
        // 全角空格和中间的空白都会去掉
        search("平安　银 行").andExpect(jsonPath("$.items[*].stockNumber", contains("000001")));
    }

    @Test
    void aliasMatches() throws Exception {
        search("宁王")
                .andExpect(jsonPath("$.items[*].stockNumber", contains("300750")))
                .andExpect(jsonPath("$.items[0].matchedBy").value("alias"))
                .andExpect(jsonPath("$.items[0].matchedTerm").value("宁王"));
        search("招行").andExpect(jsonPath("$.items[0].stockNumber").value("600036"));
        // 名称子串（第 4 档）和别名相等（第 1 档）都命中时，同一只股票只出现一次，按更好的一档上报
        search("茅台")
                .andExpect(jsonPath("$.items[*].stockNumber", contains("600519")))
                .andExpect(jsonPath("$.items[0].matchedBy").value("alias"));
        // 同一档里名称命中优先于别名：别名和名称一样时按名称上报
        term("000858", "alias", "五粮液");
        search("五粮液").andExpect(jsonPath("$.items[0].matchedBy").value("name"));
    }

    @Test
    void pinyinAndInitialsMatch() throws Exception {
        search("gzmt")
                .andExpect(jsonPath("$.items[*].stockNumber", contains("600519")))
                .andExpect(jsonPath("$.items[0].matchedBy").value("pinyin"))
                .andExpect(jsonPath("$.items[0].matchedTerm").value("gzmt"));
        search("NingDeShiDai").andExpect(jsonPath("$.items[0].stockNumber").value("300750"));
        // 拼音前缀
        search("ningde").andExpect(jsonPath("$.items[*].stockNumber", contains("300750")));
        // 首字母完全相等（第 3 档）排在首字母前缀（第 4 档）前面
        term("600036", "initials", "pa");
        search("pa").andExpect(jsonPath("$.items[*].stockNumber", contains("600036", "000001")));
    }

    @Test
    void singleLetterDoesNotMatchPinyin() throws Exception {
        search("p").andExpect(jsonPath("$.items", hasSize(0)));
    }

    @Test
    void fuzzyMatchesTyposAndIsMarked() throws Exception {
        // 拼音的模糊匹配不依赖 locale
        search("ningdeshidia")
                .andExpect(jsonPath("$.items[0].stockNumber").value("300750"))
                .andExpect(jsonPath("$.items[0].matchedBy").value("fuzzy"))
                .andExpect(jsonPath("$.items[0].matchedTerm").value("ningdeshidai"));
    }

    @Test
    void fuzzyMatchesChineseTypos() throws Exception {
        // 中文的三元组依赖数据库的 lc_ctype：C / POSIX 下中文字符不产生三元组（见 docs/database.md），这种库上跳过
        Integer trigrams = jdbc.queryForObject("SELECT cardinality(public.show_trgm('宁德时代'))", Integer.class);
        assumeTrue(trigrams != null && trigrams > 0, "数据库的 lc_ctype 不支持中文三元组，跳过中文模糊匹配");
        search("宁德时带")
                .andExpect(jsonPath("$.items[*].stockNumber", contains("300750")))
                .andExpect(jsonPath("$.items[0].matchedBy").value("fuzzy"))
                .andExpect(jsonPath("$.items[0].matchedTerm").value(nullValue()));
    }

    @Test
    void fuzzyOnlyFillsUpToLimitAfterExactMatches() throws Exception {
        // 平安银河的拼音和 pinganyinhang 只是相似：平安银行按拼音精确命中，平安银河只能进模糊档
        stock("000002", "平安银河", "深圳证券交易所", "pinganyinhe", "payh2");
        // 不足 limit 时补模糊结果：排在精确命中之后、按相似度降序（其他带 yinhang 的拼音也会进来，但更靠后），同一只股票不重复
        search("pinganyinhang")
                .andExpect(jsonPath("$.items[0].stockNumber").value("000001"))
                .andExpect(jsonPath("$.items[0].matchedBy").value("pinyin"))
                .andExpect(jsonPath("$.items[1].stockNumber").value("000002"))
                .andExpect(jsonPath("$.items[1:].matchedBy", everyItem(is("fuzzy"))))
                .andExpect(jsonPath("$.items[?(@.stockNumber == '000001')]", hasSize(1)));
        // 精确命中已经够 limit 条时不补
        mvc.perform(get(AgentApi.PREFIX + "/stocks").param("q", "pinganyinhang").param("limit", "1")
                        .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                        .header("Authorization", "Bearer " + token))
                .andExpect(jsonPath("$.items[*].stockNumber", contains("000001")))
                .andExpect(jsonPath("$.items[*].matchedBy", contains("pinyin")));
    }

    @Test
    void likeWildcardsAreLiteral() throws Exception {
        search("%").andExpect(jsonPath("$.items", hasSize(0)));
        search("__").andExpect(jsonPath("$.items", hasSize(0)));
    }

    @Test
    void stocksWithoutTermsAreStillFoundByNameAndCode() throws Exception {
        data.stockInfo("688018", "乐鑫科技", "上海证券交易所");
        search("乐鑫").andExpect(jsonPath("$.items[*].stockNumber", contains("688018")));
        search("688").andExpect(jsonPath("$.items[*].stockNumber", contains("688018")));
    }
}
