package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import java.math.BigDecimal;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * 市价单和限价单下单：价格只来自服务端（latest_quote），客户端传的 currentPrice 被忽略；
 * 没有行情、余额或持仓不足时干净地失败，不写入任何数据。
 */
class MarketOrderIT extends IntegrationTest {

    private static final String STOCK = "TEST01";

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;

    MockMvc mvc;
    int userId;
    String token;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        userId = data.newUser().getUserId();
        token = tokenService.issue(userId, "trader", false);
        data.asset(userId, "10000.00");
    }

    private ResultActions order(String type, String body) throws Exception {
        return mvc.perform(post("/api/orders/" + type).header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON).content(body));
    }

    @Test
    void marketBuyUsesServerPriceAndIgnoresClientPrice() throws Exception {
        data.quote(STOCK, "10.00");

        order("market", """
                {"symbol":"%s","quantity":100,"side":"buy","currentPrice":0.01}""".formatted(STOCK))
                .andExpect(status().isOk());

        assertThat(balance()).isEqualByComparingTo("9000.00");
        Map<String, Object> position = jdbc.queryForMap(
                "SELECT quantity, entry_price FROM user_positions WHERE user_id = ? AND symbol = ?", userId, STOCK);
        assertThat((BigDecimal) position.get("quantity")).isEqualByComparingTo("100");
        assertThat((BigDecimal) position.get("entry_price")).isEqualByComparingTo("10.00");
        Map<String, Object> record = jdbc.queryForMap(
                "SELECT price, total_value, status FROM trade_records WHERE user_id = ?", userId);
        assertThat((BigDecimal) record.get("price")).isEqualByComparingTo("10.00");
        assertThat((BigDecimal) record.get("total_value")).isEqualByComparingTo("1000.00");
        assertThat(record.get("status")).isEqualTo("EXECUTED");
        assertThat(jdbc.queryForObject("SELECT price FROM trade_orders WHERE user_id = ?", BigDecimal.class, userId))
                .isEqualByComparingTo("10.00");
    }

    @Test
    void secondBuyAveragesEntryPrice() throws Exception {
        data.quote(STOCK, "10.00");
        order("market", """
                {"symbol":"%s","quantity":100,"side":"buy"}""".formatted(STOCK)).andExpect(status().isOk());
        data.quote(STOCK, "12.00");
        order("market", """
                {"symbol":"%s","quantity":100,"side":"buy"}""".formatted(STOCK)).andExpect(status().isOk());

        Map<String, Object> position = jdbc.queryForMap(
                "SELECT quantity, entry_price FROM user_positions WHERE user_id = ? AND symbol = ?", userId, STOCK);
        assertThat((BigDecimal) position.get("quantity")).isEqualByComparingTo("200");
        assertThat((BigDecimal) position.get("entry_price")).isEqualByComparingTo("11.00");
        assertThat(balance()).isEqualByComparingTo("7800.00");
    }

    @Test
    void marketSellUsesServerPrice() throws Exception {
        data.position(userId, STOCK, "100", "8.00");
        data.quote(STOCK, "9.50");

        order("market", """
                {"symbol":"%s","quantity":40,"side":"sell","currentPrice":1000}""".formatted(STOCK))
                .andExpect(status().isOk());

        assertThat(balance()).isEqualByComparingTo("10380.00");
        assertThat(jdbc.queryForObject("SELECT quantity FROM user_positions WHERE user_id = ? AND symbol = ?",
                BigDecimal.class, userId, STOCK)).isEqualByComparingTo("60");
    }

    @Test
    void marketOrderWithoutQuoteIsRejected() throws Exception {
        order("market", """
                {"symbol":"%s","quantity":100,"side":"buy","currentPrice":10}""".formatted(STOCK))
                .andExpect(status().isConflict());

        assertNothingWritten();
    }

    @Test
    void legacyRealtimeTableIsNotAPriceSourceOutsideDev() throws Exception {
        // test profile 和生产一样没有打开 app.trading.legacy-quote-fallback
        data.tick(STOCK, "2026-10-28 10:00:00", 0.01);

        order("market", """
                {"symbol":"%s","quantity":100,"side":"buy"}""".formatted(STOCK))
                .andExpect(status().isConflict());

        assertNothingWritten();
    }

    @Test
    void marketBuyWithInsufficientBalanceIsRejected() throws Exception {
        data.quote(STOCK, "200.00");

        order("market", """
                {"symbol":"%s","quantity":100,"side":"buy"}""".formatted(STOCK))
                .andExpect(status().isUnprocessableContent());

        assertNothingWritten();
    }

    @Test
    void marketSellWithoutPositionIsRejected() throws Exception {
        data.quote(STOCK, "10.00");

        order("market", """
                {"symbol":"%s","quantity":100,"side":"sell"}""".formatted(STOCK))
                .andExpect(status().isUnprocessableContent());

        assertNothingWritten();
    }

    @Test
    void invalidOrdersAreRejected() throws Exception {
        data.quote(STOCK, "10.00");

        order("market", """
                {"symbol":"%s","quantity":-100,"side":"buy"}""".formatted(STOCK)).andExpect(status().isBadRequest());
        order("market", """
                {"symbol":"%s","quantity":100,"side":"short"}""".formatted(STOCK)).andExpect(status().isBadRequest());
        order("market", """
                {"symbol":"%s","quantity":100}""".formatted(STOCK)).andExpect(status().isBadRequest());
        order("limit", """
                {"symbol":"%s","quantity":100,"side":"buy","expectedPrice":0}""".formatted(STOCK)).andExpect(status().isBadRequest());

        assertNothingWritten();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM pending_orders WHERE user_id = ?", Integer.class, userId)).isZero();
    }

    @Test
    void limitOrderIgnoresClientPriceAndWaitsForMatching() throws Exception {
        order("limit", """
                {"symbol":"%s","quantity":100,"side":"buy","currentPrice":0.01,"expectedPrice":9.5}""".formatted(STOCK))
                .andExpect(status().isOk());

        Map<String, Object> pending = jdbc.queryForMap(
                "SELECT side, limit_price, status FROM pending_orders WHERE user_id = ?", userId);
        assertThat(pending.get("side")).isEqualTo("buy");
        assertThat((BigDecimal) pending.get("limit_price")).isEqualByComparingTo("9.5");
        assertThat(pending.get("status")).isEqualTo("pending");
        Map<String, Object> order = jdbc.queryForMap("SELECT price, limit_price FROM trade_orders WHERE user_id = ?", userId);
        assertThat(order.get("price")).as("成交价在撮合时才确定").isNull();
        assertThat((BigDecimal) order.get("limit_price")).isEqualByComparingTo("9.5");
        assertThat(balance()).as("下单时不扣款").isEqualByComparingTo("10000.00");
    }

    private BigDecimal balance() {
        return jdbc.queryForObject("SELECT account_balance FROM user_assets WHERE user_id = ?", BigDecimal.class, userId);
    }

    private void assertNothingWritten() {
        assertThat(balance()).isEqualByComparingTo("10000.00");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM trade_orders WHERE user_id = ?", Integer.class, userId)).isZero();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM trade_records WHERE user_id = ?", Integer.class, userId)).isZero();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_positions WHERE user_id = ? AND symbol = ?",
                Integer.class, userId, STOCK)).isZero();
    }
}
