package com.xinwei.kurumistock.messaging;

import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.model.TradeRecord;
import com.xinwei.kurumistock.service.PendingOrderService;
import com.xinwei.kurumistock.service.TradeOrderService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import tools.jackson.databind.json.JsonMapper;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * 业务事件落库（ADR 0021）：走真实的交易服务，验证下单/成交/撤单和 outbox_event 在同一个事务里，
 * 失败时不留事件。
 * <p>
 * {@code app.messaging.events.enabled=true} 才装配 Outbox 记录器（其他测试用空实现）。
 */
@SpringBootTest(properties = "app.messaging.events.enabled=true")
class BusinessEventRecordingIT extends IntegrationTest {

    private static final String STOCK = "EVT01";

    @Autowired TradeOrderService tradeOrderService;
    @Autowired PendingOrderService pendingOrderService;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Autowired JsonMapper json;
    @Autowired Tracer tracer;

    int userId;

    @BeforeEach
    void setUp() {
        userId = data.newUser().getUserId();
        data.asset(userId, "100000.00");
    }

    @Test
    void marketOrderRecordsFilledEventOnly() {
        data.quote(STOCK, "12.34");

        TradeRecord record = tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("10"), Side.BUY);

        assertThat(record).isNotNull();
        int orderId = orderId();
        String eventId = "order:" + orderId + ":filled";
        assertThat(eventIds()).as("市价单不记 OrderPlaced，避免消费者看到不存在的中间态").containsExactly(eventId);

        BusinessEvent event = event(eventId);
        assertThat(event.eventType()).isEqualTo("OrderFilled");
        assertThat(event.aggregateType()).isEqualTo("order");
        assertThat(event.aggregateId()).isEqualTo(String.valueOf(orderId));
        assertThat(event.schemaVersion()).isEqualTo(1);
        Map<String, Object> payload = event.payload();
        assertThat(((Number) payload.get("orderId")).intValue()).isEqualTo(orderId);
        assertThat(payload.get("pendingOrderId")).isNull();
        assertThat(((Number) payload.get("userId")).intValue()).isEqualTo(userId);
        assertThat(payload.get("symbol")).isEqualTo(STOCK);
        assertThat(payload.get("side")).isEqualTo("buy");
        assertThat(payload.get("orderType")).isEqualTo("market");
        assertThat(decimal(payload.get("quantity"))).isEqualByComparingTo("10");
        assertThat(decimal(payload.get("price"))).isEqualByComparingTo("12.34");
    }

    @Test
    void limitOrderRecordsPlacedEventAfterLinkingAllThreeTables() {
        int pendingOrderId = tradeOrderService.handleLimitOrder(userId, STOCK, new BigDecimal("100"), Side.BUY,
                new BigDecimal("9.5"), "it-placed");

        int orderId = orderId();
        String eventId = "order:" + orderId + ":placed";
        assertThat(eventIds()).containsExactly(eventId);
        assertThat(event(eventId).eventType()).isEqualTo("OrderPlaced");
        Map<String, Object> payload = event(eventId).payload();
        assertThat(((Number) payload.get("orderId")).intValue()).isEqualTo(orderId);
        assertThat(((Number) payload.get("pendingOrderId")).intValue()).isEqualTo(pendingOrderId);
        assertThat(payload.get("side")).isEqualTo("buy");
        assertThat(payload.get("orderType")).isEqualTo("limit");
        assertThat(decimal(payload.get("limitPrice"))).isEqualByComparingTo("9.5");
    }

    @Test
    void filledLimitOrderRecordsFilledEventWithActualPrice() {
        data.quote(STOCK, "9.80");
        tradeOrderService.handleLimitOrder(userId, STOCK, new BigDecimal("100"), Side.BUY, new BigDecimal("10.00"), "it-filled");

        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);

        int orderId = orderId();
        assertThat(eventIds()).containsExactly("order:" + orderId + ":filled", "order:" + orderId + ":placed");
        Map<String, Object> payload = event("order:" + orderId + ":filled").payload();
        assertThat(payload.get("orderType")).isEqualTo("limit");
        assertThat(decimal(payload.get("price"))).as("实际成交价，不是限价").isEqualByComparingTo("9.80");
    }

    @Test
    void cancellingPendingOrderRecordsCancelledEvent() {
        int pendingOrderId = tradeOrderService.handleLimitOrder(userId, STOCK, new BigDecimal("100"), Side.BUY,
                new BigDecimal("9.5"), "it-placed");

        pendingOrderService.updatePendingOrderStatus(pendingOrderId, userId, "cancelled");

        int orderId = orderId();
        String eventId = "order:" + orderId + ":cancelled";
        assertThat(eventIds()).containsExactly(eventId, "order:" + orderId + ":placed");
        Map<String, Object> payload = event(eventId).payload();
        assertThat(((Number) payload.get("pendingOrderId")).intValue()).isEqualTo(pendingOrderId);
        assertThat(decimal(payload.get("limitPrice"))).isEqualByComparingTo("9.5");
    }

    @Test
    void deletingPendingOrderRecordsCancelledEvent() {
        int pendingOrderId = tradeOrderService.handleLimitOrder(userId, STOCK, new BigDecimal("100"), Side.SELL,
                new BigDecimal("11.5"), "it-deleted");

        pendingOrderService.deletePendingOrder(pendingOrderId, userId);

        int orderId = orderId();
        String eventId = "order:" + orderId + ":cancelled";
        assertThat(eventIds()).containsExactly(eventId, "order:" + orderId + ":placed");
        assertThat(event(eventId).payload().get("side")).isEqualTo("sell");
    }

    @Test
    void recordsTraceParentOfCurrentSpan() {
        data.quote(STOCK, "12.34");
        Span span = tracer.spanBuilder().name("order.place").kind(Span.Kind.PRODUCER).start();

        try (Tracer.SpanInScope ignored = tracer.withSpan(span)) {
            tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("10"), Side.BUY);

            String traceParent = jdbc.queryForObject(
                    "SELECT trace_parent FROM outbox_event WHERE payload->'payload'->>'userId' = ?", String.class,
                    String.valueOf(userId));
            assertThat(traceParent).as("记录事件时抓的是当前 span 的 traceparent")
                    .matches("00-" + span.context().traceId() + "-[0-9a-f]{16}-[0-9a-f]{2}");
        } finally {
            span.end();
        }
    }

    @Test
    void rejectedOrdersWriteNoEvent() {
        // 没有行情：409，不写任何数据
        assertThatThrownBy(() -> tradeOrderService.handleMarketOrder(userId, "NOQUOTE", new BigDecimal("10"), Side.BUY))
                .isInstanceOf(org.springframework.web.server.ResponseStatusException.class);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM outbox_event WHERE payload->'payload'->>'userId' = ?",
                Integer.class, String.valueOf(userId))).isZero();

        // 余额不足：422，事件随业务回滚
        data.quote(STOCK, "200.00");
        assertThatThrownBy(() -> tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("1000"), Side.BUY))
                .isInstanceOf(TradeOrderService.OrderRejectedException.class);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM outbox_event WHERE payload->'payload'->>'userId' = ?",
                Integer.class, String.valueOf(userId))).isZero();
    }

    private int orderId() {
        return jdbc.queryForObject("SELECT order_id FROM trade_orders WHERE user_id = ?", Integer.class, userId);
    }

    private List<String> eventIds() {
        return jdbc.queryForList("SELECT event_id FROM outbox_event WHERE payload->'payload'->>'userId' = ? ORDER BY event_id",
                String.class, String.valueOf(userId));
    }

    /** outbox_event.payload 存的是整个事件的 JSON，这里反序列化回事件再取业务字段。 */
    private BusinessEvent event(String eventId) {
        String text = jdbc.queryForObject("SELECT payload::text FROM outbox_event WHERE event_id = ?", String.class,
                eventId);
        return json.readValue(text, BusinessEvent.class);
    }

    private static BigDecimal decimal(Object value) {
        return value == null ? null : new BigDecimal(value.toString());
    }
}
