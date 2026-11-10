package com.xinwei.kurumistock.stats;

import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.temporal.ChronoUnit;
import java.util.HashMap;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * 个人交易统计（ADR 0021，workflow ②）：统计组 handler 的幂等累加，以及
 * {@code GET /api/stats/me/trade-daily} 只能看到自己的数据。
 */
class TradeStatApiIT extends IntegrationTest {

    static final ZoneId SHANGHAI = ZoneId.of("Asia/Shanghai");

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @Autowired StatisticsEventHandler handler;
    @Autowired JdbcTemplate jdbc;
    @Value("${app.messaging.rocketmq.stats-consumer-group:kurumi-stats-consumer}") String statsConsumerGroup;
    @Value("${app.messaging.rocketmq.consumer-group:kurumi-notification-consumer}") String notificationConsumerGroup;

    MockMvc mvc;
    int userId;
    String token;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        userId = data.newUser().getUserId();
        token = tokenService.issue(userId, "trader", false);
    }

    @Test
    void requestsWithoutTokenAreRejected() throws Exception {
        mvc.perform(get("/api/stats/me/trade-daily")).andExpect(status().isUnauthorized());
    }

    @Test
    void statsHandlerOnlySupportsTheThreeOrderEvents() {
        assertThat(handler.supports(BusinessEvent.ORDER_PLACED)).isTrue();
        assertThat(handler.supports(BusinessEvent.ORDER_FILLED)).isTrue();
        assertThat(handler.supports(BusinessEvent.ORDER_CANCELLED)).isTrue();
        assertThat(handler.supports("SomethingElse")).isFalse();
        assertThat(handler.consumerGroup()).isEqualTo(statsConsumerGroup);
        assertThat(handler.consumerGroup()).isNotEqualTo(notificationConsumerGroup);
    }

    @Test
    void repeatedDeliveryCountsOnceAndKeepsOneLedgerRow() {
        BusinessEvent event = filled("order:1:filled", userId, Instant.now(), "10", "12.345");

        handler.handle(event);
        handler.handle(event);
        handler.handle(event);

        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_trade_stat WHERE user_id = ?", Integer.class, userId))
                .as("一个事件只累加一次").isEqualTo(1);
        Map<String, Object> row = jdbc.queryForMap(
                "SELECT placed_count, filled_count, cancelled_count, filled_quantity, filled_amount "
                        + "FROM user_trade_stat WHERE user_id = ?", userId);
        assertThat(row.get("placed_count")).isEqualTo(0);
        assertThat(row.get("filled_count")).isEqualTo(1);
        assertThat(row.get("cancelled_count")).isEqualTo(0);
        assertThat((BigDecimal) row.get("filled_quantity")).isEqualByComparingTo("10");
        assertThat((BigDecimal) row.get("filled_amount")).isEqualByComparingTo("123.450");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM consumed_event WHERE consumer_group = ? AND event_id = ?",
                Integer.class, handler.consumerGroup(), event.eventId()))
                .as("统计组有自己的 consumed_event 账本").isEqualTo(1);
    }

    @Test
    void differentEventsForTheSameDayAndSymbolMergeIntoOneRow() {
        handler.handle(filled("order:2:filled", userId, Instant.now(), "10", "12.345"));
        handler.handle(placed("order:3:placed", userId, Instant.now(), "4"));
        handler.handle(cancelled("order:4:cancelled", userId, Instant.now(), "4"));

        Map<String, Object> row = jdbc.queryForMap(
                "SELECT placed_count, filled_count, cancelled_count, filled_quantity, filled_amount "
                        + "FROM user_trade_stat WHERE user_id = ?", userId);
        assertThat(row.get("placed_count")).isEqualTo(1);
        assertThat(row.get("filled_count")).isEqualTo(1);
        assertThat(row.get("cancelled_count")).isEqualTo(1);
        assertThat((BigDecimal) row.get("filled_amount")).isEqualByComparingTo("123.450");
    }

    @Test
    void incompleteEventsAreNotMarkedConsumed() {
        // 没有 price 的成交事件：报不出成交额，不能记 consumed_event，否则补发时也永远统计不到
        handler.handle(new BusinessEvent("order:5:filled", BusinessEvent.ORDER_FILLED, "order", "5", Instant.now(), 1,
                payload(userId, "600000.SH", Map.of("quantity", "10"))));

        assertThat(jdbc.queryForObject("SELECT count(*) FROM consumed_event WHERE consumer_group = ? AND event_id = ?",
                Integer.class, handler.consumerGroup(), "order:5:filled")).isZero();
    }

    @Test
    void listsOnlyOwnRowsInReverseDateOrder() throws Exception {
        int other = data.newUser().getUserId();
        LocalDate today = LocalDate.now(SHANGHAI);
        // 昨天成交，今天挂单：同一天里既有成交又有下单时按日期倒序，同一天按 symbol 升序
        handler.handle(filled("order:6:filled", userId, Instant.now().minus(1, ChronoUnit.DAYS), "10", "12.345"));
        handler.handle(filled("order:7:filled", other, Instant.now(), "10", "12.345"));
        jdbc.update("INSERT INTO user_trade_stat (user_id, stat_date, symbol, placed_count) VALUES (?, ?, ?, 2)",
                userId, today, "000001.SZ");

        mvc.perform(get("/api/stats/me/trade-daily").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(2))
                .andExpect(jsonPath("$[0].symbol").value("000001.SZ"))
                .andExpect(jsonPath("$[0].placedCount").value(2))
                .andExpect(jsonPath("$[0].statDate").value(today.toString()))
                .andExpect(jsonPath("$[1].symbol").value("600000.SH"))
                .andExpect(jsonPath("$[1].filledCount").value(1))
                .andExpect(jsonPath("$[1].filledAmount").isNumber())
                .andExpect(jsonPath("$[1].statDate").value(today.minusDays(1).toString()));
    }

    @Test
    void defaultRangeCoversTheLastSevenDaysAndExcludesOlderOnes() throws Exception {
        handler.handle(filled("order:8:filled", userId, Instant.now(), "10", "12.345"));
        handler.handle(filled("order:9:filled", userId, Instant.now().minus(30, ChronoUnit.DAYS), "10", "12.345"));
        // 第 7 天（含）还在默认窗口里，第 8 天不在
        handler.handle(filled("order:10:filled", userId, Instant.now().minus(6, ChronoUnit.DAYS), "1", "1"));
        handler.handle(filled("order:11:filled", userId, Instant.now().minus(7, ChronoUnit.DAYS), "1", "1"));

        mvc.perform(get("/api/stats/me/trade-daily").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(2));
    }

    @Test
    void explicitRangeFiltersByDateInclusive() throws Exception {
        LocalDate day = LocalDate.now(SHANGHAI).minusDays(3);
        jdbc.update("INSERT INTO user_trade_stat (user_id, stat_date, symbol, placed_count) VALUES (?, ?, ?, 1)",
                userId, day, "600000.SH");

        mvc.perform(get("/api/stats/me/trade-daily?from=" + day).header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(1))
                .andExpect(jsonPath("$[0].statDate").value(day.toString()));

        mvc.perform(get("/api/stats/me/trade-daily?to=" + day.minusDays(1)).header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(0));

        // from 晚于 to：空结果，不是 500
        mvc.perform(get("/api/stats/me/trade-daily?from=" + day + "&to=" + day.minusDays(2))
                        .header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(0));
    }

    @Test
    void eventsOfAnotherConsumerGroupAreStillUnknownToTheStatsLedger() {
        // 统计组只用自己的组名记账：通知组消费过的事件在统计组看来仍然是新的
        jdbc.update("INSERT INTO consumed_event (consumer_group, event_id) VALUES (?, ?)",
                "kurumi-notification-consumer", "order:12:filled");

        handler.handle(filled("order:12:filled", userId, Instant.now(), "2", "3"));

        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_trade_stat WHERE user_id = ?", Integer.class, userId))
                .isEqualTo(1);
    }

    private static BusinessEvent filled(String eventId, int userId, Instant at, String quantity, String price) {
        return new BusinessEvent(eventId, BusinessEvent.ORDER_FILLED, "order", "1", at, 1,
                payload(userId, "600000.SH", Map.of("quantity", quantity, "price", price)));
    }

    private static BusinessEvent placed(String eventId, int userId, Instant at, String quantity) {
        return new BusinessEvent(eventId, BusinessEvent.ORDER_PLACED, "order", "1", at, 1,
                payload(userId, "600000.SH", Map.of("quantity", quantity, "limitPrice", "12.345")));
    }

    private static BusinessEvent cancelled(String eventId, int userId, Instant at, String quantity) {
        return new BusinessEvent(eventId, BusinessEvent.ORDER_CANCELLED, "order", "1", at, 1,
                payload(userId, "600000.SH", Map.of("quantity", quantity, "limitPrice", "12.345")));
    }

    private static Map<String, Object> payload(int userId, String symbol, Map<String, Object> extra) {
        Map<String, Object> payload = new HashMap<>();
        payload.put("userId", userId);
        payload.put("symbol", symbol);
        payload.putAll(extra);
        return payload;
    }
}
