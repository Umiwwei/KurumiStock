package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.model.UserAsset;
import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.jooq.DSLContext;
import org.jooq.ExecuteListener;
import org.jooq.ExecuteType;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import java.math.BigDecimal;
import java.util.Arrays;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 持仓市值和总资产在读取时按最新价计算，随行情变化（ADR 0012）。 */
class AssetValuationIT extends IntegrationTest {

    private static final String STOCK = "TEST06";
    private static final String OTHER = "TEST07";

    @Autowired TestData data;
    @Autowired AssetService assetService;
    @Autowired TradeOrderService tradeOrderService;
    @Autowired JdbcTemplate jdbc;
    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired DSLContext dsl;

    int userId;

    @BeforeEach
    void setUp() {
        userId = data.newUser().getUserId();
        data.asset(userId, "1000.00");
    }

    @Test
    void positionValueFollowsTheLatestQuote() {
        data.position(userId, STOCK, "100", "10.00");
        data.quote(STOCK, "12.00");
        assertValuation("1200.00", "2200.00");

        // 行情变了，不用等成交就能看到新的市值
        data.quote(STOCK, "8.50");
        assertValuation("850.00", "1850.00");
    }

    @Test
    void positionsInTheSameStockAreAddedUpAndClosedOnesIgnored() {
        data.position(userId, STOCK, "100", "10.00");
        data.position(userId, STOCK, "50", "11.00");
        jdbc.update("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, entry_time, status) "
                + "VALUES (?, ?, 999, 1, now(), 'closed')", userId, STOCK);
        data.quote(STOCK, "12.00");

        assertValuation("1800.00", "2800.00");
    }

    @Test
    void stocksWithoutQuoteAreValuedAtCost() {
        data.position(userId, STOCK, "100", "10.00");
        data.position(userId, OTHER, "10", "20.00");
        data.quote(STOCK, "12.00");

        // TEST07 没有行情：按成本 10 × 20 = 200 计入
        assertValuation("1400.00", "2400.00");
    }

    @Test
    void valuationIsCorrectRightAfterATrade() {
        data.quote(STOCK, "10.00");
        tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("50"), Side.BUY);
        assertValuation("500.00", "1000.00");

        data.quote(STOCK, "11.00");
        assertValuation("550.00", "1050.00");
    }

    @Test
    void assetEndpointReturnsLiveValues() throws Exception {
        data.position(userId, STOCK, "100", "10.00");
        data.quote(STOCK, "12.00");
        MockMvc mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        String token = tokenService.issue(userId, "investor", false);

        mvc.perform(get("/assets/" + userId).header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.accountBalance").value(1000.00))
                .andExpect(jsonPath("$.positionValue").value(1200.00))
                .andExpect(jsonPath("$.totalAssets").value(2200.00));
    }

    @Test
    void noAccountGivesNull() {
        int other = data.newUser().getUserId();
        assertThat(assetService.getAssetByUserId(other)).isNull();
    }

    @Test
    void emptyPortfolioKeepsTheCashBalance() {
        assertValuation("0.00", "1000.00");
    }

    @Test
    void batchValuationPreservesPrecisionAndCostFallbacks() {
        data.position(userId, STOCK, "123", "10");
        data.position(userId, OTHER, "2", "20");
        data.position(userId, "ROUND_ZERO", "1", "7");
        data.position(userId, "NO_QUOTE", "4", "5");
        data.quote(STOCK, "12.345678");
        data.quote(OTHER, "0");
        data.quote("ROUND_ZERO", "0.0004");

        // 12.346 × 123 + 40 + 7 + 20；若错误使用原始八位报价，结果会变成 1585.52。
        assertValuation("1585.56", "2585.56");
    }

    @Test
    void quoteReadsStayConstantAsThePortfolioGrows() {
        assertThat(quoteSelects(() -> assertValuation("0.00", "1000.00"))).isZero();
        data.position(userId, STOCK, "100", "10");
        data.position(userId, OTHER, "10", "20");
        data.quote(STOCK, "12");
        data.quote(OTHER, "20");
        assertThat(quoteSelects(() -> assertValuation("1400.00", "2400.00"))).isOne();
    }

    /** 统计真实 jOOQ 报价 SELECT；MyBatis 的账户/持仓查询不在这里混算。 */
    private int quoteSelects(Runnable action) {
        var config = dsl.configuration();
        var original = config.executeListenerProviders();
        var providers = Arrays.copyOf(original, original.length + 1);
        var count = new AtomicInteger();
        Thread owner = Thread.currentThread();
        providers[original.length] = () -> ExecuteListener.onExecuteStart(ctx -> {
            if (Thread.currentThread() == owner && ctx.type() == ExecuteType.READ) {
                count.incrementAndGet();
            }
        });
        config.set(providers);
        try {
            action.run();
            return count.get();
        } finally {
            config.set(original);
        }
    }

    private void assertValuation(String positionValue, String totalAssets) {
        UserAsset asset = assetService.getAssetByUserId(userId);
        assertThat(asset.getPositionValue()).isEqualByComparingTo(positionValue);
        assertThat(asset.getTotalAssets()).isEqualByComparingTo(totalAssets);
    }
}
