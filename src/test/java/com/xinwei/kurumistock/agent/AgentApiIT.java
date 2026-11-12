package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import static org.hamcrest.Matchers.contains;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.nullValue;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * Agent 内部接口的计算口径。数据和 agent/evals/fixtures/_base.sql 里 eval_alice 的一致，
 * 断言的数字也就是评测期望值 SQL（agent/evals/expected/）算出来的值。
 */
class AgentApiIT extends IntegrationTest {

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Value("${app.agent.service-token}") String serviceToken;

    MockMvc mvc;
    int alice;
    String aliceToken;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        alice = data.newUser().getUserId();
        aliceToken = data.delegate(tokenService.issue(alice, "alice", false));

        data.stockInfo("000001", "平安银行", "深圳证券交易所");
        data.stockInfo("600519", "贵州茅台", "上海证券交易所");
        data.stockInfo("000858", "五粮液", "深圳证券交易所");
        data.stockInfo("300750", "宁德时代", "深圳证券交易所");
        data.stockInfo("688018", "乐鑫科技", "上海证券交易所");
        data.tick("000001", "2026-10-27 14:55", 11.15);
        data.tick("000001", "2026-10-27 15:00", 11.20);
        data.tick("600519", "2026-10-27 14:55", 1455);
        data.tick("600519", "2026-10-27 15:00", 1450);
        data.tick("000858", "2026-10-27 15:00", 132.5);
        data.dailyBar("000001", "2026-10-21", 10.80, 10.90);
        data.dailyBar("000001", "2026-10-22", 10.90, 10.85);
        data.dailyBar("000001", "2026-10-23", 10.85, 11.05);
        data.dailyBar("000001", "2026-10-26", 11.05, 11.10);
        data.dailyBar("000001", "2026-10-27", 11.10, 11.20);

        jdbc.update("INSERT INTO user_assets (user_id, account_balance, total_assets, position_value) VALUES (?, 200000, 225700, 25700)", alice);
        position("000001", 1000, 10.5, "OPEN");
        position("600519", 10, 1500, "OPEN");
        jdbc.update("INSERT INTO user_pick_stock (stock_number, user_id, pick_time, importance_rate) VALUES "
                + "('000858', ?, '2026-10-18 09:30', 3), ('300750', ?, '2026-10-19 09:30', 5)", alice, alice);
    }

    private void position(String symbol, double quantity, double price, String status) {
        jdbc.update("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, entry_time, status) "
                + "VALUES (?, ?, ?, ?, '2026-10-20 10:00', ?)", alice, symbol, quantity, price, status);
    }

    private ResultActions call(String path) throws Exception {
        return mvc.perform(get(AgentApi.PREFIX + path)
                .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                .header("Authorization", "Bearer " + aliceToken));
    }

    @Test
    void positionsCarryMarketValueAndPnlComputedFromLatestPrice() throws Exception {
        call("/positions")
                .andExpect(status().isOk())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_JSON))
                .andExpect(jsonPath("$.items[*].stockNumber", contains("000001", "600519")))
                .andExpect(jsonPath("$.items[0].stockName").value("平安银行"))
                .andExpect(jsonPath("$.items[0].lastPrice").value(11.2))
                .andExpect(jsonPath("$.items[0].marketValue").value(11200.0))
                // expected/alice_pnl_000001.sql：(11.2 − 10.5) × 1000
                .andExpect(jsonPath("$.items[0].unrealizedPnl").value(700.0))
                .andExpect(jsonPath("$.items[0].unrealizedPnlPct").value(6.67))
                .andExpect(jsonPath("$.items[1].unrealizedPnl").value(-500.0));
    }

    @Test
    void multipleBuysOfOneStockAreMergedWithWeightedCost() throws Exception {
        // 旧交易流程每笔买入一条记录，状态是小写 open
        position("000001", 1000, 11.5, "open");
        position("000001", 500, 9, "closed");
        call("/positions")
                .andExpect(jsonPath("$.items[0].quantity").value(2000.0))
                .andExpect(jsonPath("$.items[0].costPrice").value(11.0))
                .andExpect(jsonPath("$.items[0].unrealizedPnl").value(400.0));
    }

    @Test
    void accountTotalsUseLivePricesNotTheCachedAssetRow() throws Exception {
        data.stockInfo("601318", "中国平安", "上海证券交易所");
        position("601318", 100, 50, "OPEN");   // 没有行情

        call("/account")
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.cash").value(200000.0))
                .andExpect(jsonPath("$.marketValue").value(25700.0))
                .andExpect(jsonPath("$.totalAssets").value(225700.0))
                // expected/alice_total_pnl.sql 只算有行情的持仓
                .andExpect(jsonPath("$.unrealizedPnl").value(200.0))
                .andExpect(jsonPath("$.positionCount").value(3))
                .andExpect(jsonPath("$.unpricedStocks", contains("601318")))
                .andExpect(jsonPath("$.priceTime").value("2026-10-27T15:00:00"));
    }

    @Test
    void userWithoutAssetRowGetsAccountNotFound() throws Exception {
        jdbc.update("DELETE FROM user_assets WHERE user_id = ?", alice);
        call("/account")
                .andExpect(status().isNotFound())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.code").value("account_not_found"));
    }

    @Test
    void quoteHasChangeAgainstPreviousClose() throws Exception {
        call("/stocks/000001/quote")
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.stockName").value("平安银行"))
                .andExpect(jsonPath("$.price").value(11.2))
                .andExpect(jsonPath("$.priceTime").value("2026-10-27T15:00:00"))
                .andExpect(jsonPath("$.prevClose").value(11.1))
                .andExpect(jsonPath("$.change").value(0.1))
                .andExpect(jsonPath("$.changePct").value(0.9));
        call("/stocks/600519/quote")
                .andExpect(jsonPath("$.price").value(1450.0))
                .andExpect(jsonPath("$.prevClose").value(nullValue()));
    }

    @Test
    void unknownStockAndMissingQuoteAreDistinguishable() throws Exception {
        call("/stocks/999999/quote")
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("stock_not_found"))
                .andExpect(jsonPath("$.type").value("urn:kurumistock:agent:stock_not_found"));
        call("/stocks/688018/quote")
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("quote_not_found"));
        call("/stocks/999999/bars").andExpect(jsonPath("$.code").value("stock_not_found"));
    }

    @Test
    void invalidArgumentsAreProblemDetails() throws Exception {
        call("/stocks/60051/quote")
                .andExpect(status().isBadRequest())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.code").value("invalid_argument"));
        call("/trades?limit=0").andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("invalid_argument"));
        call("/stocks/000001/bars?from=yesterday").andExpect(jsonPath("$.code").value("invalid_argument"));
        call("/stocks/000001/bars?from=2026-10-27&to=2026-10-21").andExpect(jsonPath("$.code").value("invalid_argument"));
        call("/stocks").andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("invalid_argument"));
        mvc.perform(get(AgentApi.PREFIX + "/stocks").param("q", "  ")
                        .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                        .header("Authorization", "Bearer " + aliceToken))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("invalid_argument"));
    }

    @Test
    void dailyBarsReturnTheLatestNInAscendingOrderWithSummary() throws Exception {
        call("/stocks/000001/bars?limit=5")
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items", hasSize(5)))
                .andExpect(jsonPath("$.items[0].date").value("2026-10-21"))
                .andExpect(jsonPath("$.items[4].date").value("2026-10-27"))
                // expected/bars_000001_max_close.sql、bars_000001_change_pct.sql
                .andExpect(jsonPath("$.summary.maxClose").value(11.2))
                .andExpect(jsonPath("$.summary.changePct").value(2.75));
        call("/stocks/000001/bars?limit=2")
                .andExpect(jsonPath("$.items[*].date", contains("2026-10-26", "2026-10-27")));
        call("/stocks/000001/bars?from=2026-10-22&to=2026-10-23")
                .andExpect(jsonPath("$.items[*].date", contains("2026-10-22", "2026-10-23")))
                .andExpect(jsonPath("$.summary.minClose").value(10.85));
        call("/stocks/600519/bars")
                .andExpect(jsonPath("$.items", hasSize(0)))
                .andExpect(jsonPath("$.summary").value(nullValue()));
    }

    @Test
    void stockSearchMatchesCodePrefixOrNameAndTreatsWildcardsLiterally() throws Exception {
        call("/stocks?q=宁德").andExpect(jsonPath("$.items[*].stockNumber", contains("300750")));
        call("/stocks?q=600519").andExpect(jsonPath("$.items[0].stockName").value("贵州茅台"));
        call("/stocks?q=000").andExpect(jsonPath("$.items[*].stockNumber", contains("000001", "000858")));
        call("/stocks?q=%25").andExpect(jsonPath("$.items", hasSize(0)));
        call("/stocks?q=_").andExpect(jsonPath("$.items", hasSize(0)));
    }

    @Test
    void watchlistIsOrderedByImportanceWithLatestPrice() throws Exception {
        call("/watchlist")
                .andExpect(jsonPath("$.items[*].stockNumber", contains("300750", "000858")))
                .andExpect(jsonPath("$.items[0].lastPrice").value(nullValue()))
                .andExpect(jsonPath("$.items[1].stockName").value("五粮液"))
                .andExpect(jsonPath("$.items[1].lastPrice").value(132.5));
    }

    @Test
    void tradesAreNewestFirstAndNormalized() throws Exception {
        jdbc.update("INSERT INTO trade_records (user_id, symbol, order_type, trade_type, quantity, price, total_value, trade_time, status) VALUES "
                + "(?, '600519', 'MARKET', 'BUY', 10, 1500, 15000, '2026-10-15 10:00', 'EXECUTED'),"
                + "(?, '000001', 'market', 'buy', 1000, 10.5, NULL, '2026-10-20 10:00', 'EXECUTED')", alice, alice);
        call("/trades?limit=1")
                .andExpect(jsonPath("$.items", hasSize(1)))
                .andExpect(jsonPath("$.items[0].stockNumber").value("000001"))
                .andExpect(jsonPath("$.items[0].totalValue").value(10500.0));
        call("/trades")
                .andExpect(jsonPath("$.items[1].side").value("buy"))
                .andExpect(jsonPath("$.items[1].orderType").value("market"))
                .andExpect(jsonPath("$.items[1].stockName").value("贵州茅台"));
    }

    @Test
    void newsAndForumSearchReturnExcerptsOnly() throws Exception {
        String longContent = "白酒".repeat(400);
        jdbc.update("INSERT INTO news (title, content, source, category, create_time) VALUES "
                + "('白酒板块午后走弱', ?, '测试新闻社', '行业', '2026-10-27 13:30'),"
                + "('平安银行三季报', '净利润增长', '测试新闻社', '公司', '2026-10-24 18:00')", longContent);
        jdbc.update("INSERT INTO forum_posts (user_id, title, content, status, create_time) VALUES "
                + "(?, '宁德时代怎么看', '长期看好', 'normal', '2026-10-26 10:00'),"
                + "(?, '宁德时代（已删）', '违规内容', 'deleted', '2026-10-26 11:00')", alice, alice);

        call("/news?q=白酒")
                .andExpect(jsonPath("$.items", hasSize(1)))
                .andExpect(jsonPath("$.items[0].excerpt").value(longContent.substring(0, ContentRepository.EXCERPT_LENGTH)))
                .andExpect(jsonPath("$.items[0].publishedAt").value("2026-10-27T13:30:00"));
        call("/news").andExpect(jsonPath("$.items[*].title", contains("白酒板块午后走弱", "平安银行三季报")));
        call("/forum/posts?q=宁德时代")
                .andExpect(jsonPath("$.items[*].title", contains("宁德时代怎么看")))
                .andExpect(jsonPath("$.items[0].likeCount").value(0));
    }
}
