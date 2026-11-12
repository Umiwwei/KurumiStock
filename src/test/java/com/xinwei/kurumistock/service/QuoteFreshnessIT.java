package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.model.PendingOrder;
import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.TestPropertySource;
import org.springframework.web.server.ResponseStatusException;

import java.math.BigDecimal;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * 打开报价新鲜度检查（{@code app.trading.quote-max-age}）之后：行情源停了，不能再按停之前的最后一个价格成交。
 * 新鲜度按报价写进 latest_quote 的时间算，不按行情自己带的时间。
 */
@TestPropertySource(properties = "app.trading.quote-max-age=30s")
class QuoteFreshnessIT extends IntegrationTest {

    private static final String STOCK = "TESTQF";

    @Autowired TestData data;
    @Autowired TradeOrderService tradeOrderService;
    @Autowired PendingOrderService pendingOrderService;
    @Autowired JdbcTemplate jdbc;

    int userId;

    @BeforeEach
    void setUp() {
        userId = data.newUser().getUserId();
        data.asset(userId, "10000.00");
        data.quote(STOCK, "10.00");
    }

    @Test
    void marketOrderIsRefusedOnStaleQuote() {
        receivedSecondsAgo(31);

        assertThatThrownBy(() -> tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("100"), Side.BUY))
                .isInstanceOfSatisfying(ResponseStatusException.class,
                        e -> assertThat(e.getStatusCode()).isEqualTo(HttpStatus.CONFLICT))
                .hasMessageContaining("行情已过期");

        assertThat(balance()).isEqualByComparingTo("10000.00");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM trade_orders WHERE user_id = ?", Integer.class, userId)).isZero();
    }

    @Test
    void marketOrderFillsOnFreshQuoteEvenIfMarketTimestampIsOld() {
        // 回放的行情：行情时间是历史时间，但报价是刚写进来的
        jdbc.update("UPDATE latest_quote SET ts = now() - interval '30 days' WHERE symbol = ?", STOCK);
        receivedSecondsAgo(5);

        tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("100"), Side.BUY);

        assertThat(balance()).isEqualByComparingTo("9000.00");
    }

    @Test
    void pendingOrderWaitsForAFreshQuote() {
        PendingOrder order = new PendingOrder();
        order.setUserId(userId);
        order.setStockNumber(STOCK);
        order.setSide("buy");
        order.setQuantity(new BigDecimal("100"));
        order.setLimitPrice(new BigDecimal("10.00"));
        pendingOrderService.createPendingOrder(order);
        receivedSecondsAgo(31);

        assertThat(pendingOrderService.executePendingOrders()).as("价格够了，但报价过期").isZero();
        assertThat(jdbc.queryForObject("SELECT status FROM pending_orders WHERE pending_order_id = ?",
                String.class, order.getPendingOrderId())).isEqualTo("pending");

        receivedSecondsAgo(0);

        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);
    }

    private void receivedSecondsAgo(int seconds) {
        jdbc.update("UPDATE latest_quote SET update_time = now() - make_interval(secs => ?) WHERE symbol = ?", seconds, STOCK);
    }

    private BigDecimal balance() {
        return jdbc.queryForObject("SELECT account_balance FROM user_assets WHERE user_id = ?", BigDecimal.class, userId);
    }
}
