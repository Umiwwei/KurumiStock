package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 通知消费者（ADR 0021）：同一个事件重复投递多次，user_notification 只落一行，consumed_event 也只有一行。
 */
class NotificationConsumerIT extends IntegrationTest {

    @Autowired NotificationService notificationService;
    @Autowired NotificationEventHandler handler;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;

    int userId;

    @BeforeEach
    void setUp() {
        userId = data.newUser().getUserId();
    }

    @Test
    void duplicateDeliveryCreatesSingleNotification() {
        BusinessEvent event = filledEvent("order:10:filled");

        notificationService.handle(event);
        notificationService.handle(event);
        notificationService.handle(event);

        assertThat(count("user_notification")).as("重复投递只落一条通知").isEqualTo(1);
        assertThat(count("consumed_event")).as("消费幂等记录也只有一行").isEqualTo(1);
        Map<String, Object> row = jdbc.queryForMap(
                "SELECT type, title, content, is_read FROM user_notification WHERE user_id = ?", userId);
        assertThat(row.get("type")).isEqualTo("ORDER_FILLED");
        assertThat(row.get("title")).isEqualTo("成交提醒");
        assertThat(row.get("content")).isEqualTo("成交提醒：买入 000001 10 股 @ 12.340");
        assertThat(row.get("is_read")).isEqualTo(false);
    }

    @Test
    void cancelledEventCreatesCancelNotification() {
        notificationService.handle(cancelledEvent("order:11:cancelled"));

        Map<String, Object> row = jdbc.queryForMap(
                "SELECT type, title, content FROM user_notification WHERE user_id = ?", userId);
        assertThat(row.get("type")).isEqualTo("ORDER_CANCELLED");
        assertThat(row.get("title")).isEqualTo("撤单提醒");
        assertThat((String) row.get("content")).contains("卖出").contains("000001").contains("9.500");
    }

    @Test
    void handlerOnlySupportsNotificationEvents() {
        assertThat(handler.supports("OrderFilled")).isTrue();
        assertThat(handler.supports("OrderCancelled")).isTrue();
        assertThat(handler.supports("OrderPlaced")).isFalse();
    }

    @Test
    void otherUsersNotificationsAreNotTouched() {
        int other = data.newUser().getUserId();
        notificationService.handle(filledEvent("order:12:filled"));

        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_notification WHERE user_id = ?", Integer.class,
                other)).isZero();
        assertThat(notificationService.unreadCount(other)).isZero();
    }

    private int count(String table) {
        return jdbc.queryForObject("SELECT count(*) FROM " + table + " WHERE " +
                ("user_notification".equals(table) ? "user_id = ?" : "event_id = ?"), Integer.class,
                "user_notification".equals(table) ? userId : "order:10:filled");
    }

    private BusinessEvent filledEvent(String eventId) {
        return new BusinessEvent(eventId, BusinessEvent.ORDER_FILLED, BusinessEvent.AGGREGATE_TYPE_ORDER, "10",
                Instant.now(), 1, payload(new BigDecimal("12.340"), null));
    }

    private BusinessEvent cancelledEvent(String eventId) {
        Map<String, Object> payload = payload(null, new BigDecimal("9.500"));
        payload.put("side", "sell");
        return new BusinessEvent(eventId, BusinessEvent.ORDER_CANCELLED, BusinessEvent.AGGREGATE_TYPE_ORDER, "11",
                Instant.now(), 1, payload);
    }

    private Map<String, Object> payload(BigDecimal price, BigDecimal limitPrice) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("orderId", 10);
        payload.put("pendingOrderId", null);
        payload.put("userId", userId);
        payload.put("symbol", "000001");
        payload.put("side", "buy");
        payload.put("orderType", "market");
        payload.put("quantity", 10);
        if (price != null) {
            payload.put("price", price);
        } else {
            payload.put("limitPrice", limitPrice);
        }
        return payload;
    }
}
