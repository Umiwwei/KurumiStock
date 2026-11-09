package com.xinwei.kurumistock.stats;

import com.xinwei.kurumistock.marketdata.MarketDataProperties;
import com.xinwei.kurumistock.messaging.BusinessEvent;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

/**
 * 事件到统计增量的映射、幂等和日期口径，不依赖数据库（ADR 0021，workflow ②）。
 */
class TradeStatServiceTest {

    static final String CONSUMER_GROUP = "kurumi-stats-consumer";
    static final int USER_ID = 7;
    static final String SYMBOL = "600000.SH";
    static final ZoneId SHANGHAI = ZoneId.of("Asia/Shanghai");

    TradeStatRepository repository = mock(TradeStatRepository.class);
    TradeStatService service;

    @BeforeEach
    void setUp() {
        // 只用得到 zone，另外两段配置对统计没有影响
        service = new TradeStatService(repository, new MarketDataProperties(null, null, SHANGHAI), CONSUMER_GROUP);
    }

    @Test
    void placedEventIncrementsOnlyPlacedCount() {
        allowConsume();

        service.handle(event(BusinessEvent.ORDER_PLACED, Instant.parse("2026-11-09T02:00:00Z"),
                payload(Map.of("quantity", "10", "limitPrice", "12.345"))));

        TradeStatDelta delta = capturedDelta();
        assertThat(delta.placedCount()).isEqualTo(1);
        assertThat(delta.filledCount()).isZero();
        assertThat(delta.cancelledCount()).isZero();
        assertThat(delta.filledQuantity()).isEqualByComparingTo(BigDecimal.ZERO);
        assertThat(delta.filledAmount()).isEqualByComparingTo(BigDecimal.ZERO);
    }

    @Test
    void filledEventAccumulatesQuantityAndAmount() {
        allowConsume();

        service.handle(event(BusinessEvent.ORDER_FILLED, Instant.parse("2026-11-09T02:00:00Z"),
                payload(Map.of("quantity", "10", "price", "12.345"))));

        TradeStatDelta delta = capturedDelta();
        assertThat(delta.filledCount()).isEqualTo(1);
        assertThat(delta.filledQuantity()).isEqualByComparingTo(new BigDecimal("10"));
        assertThat(delta.filledAmount()).isEqualByComparingTo(new BigDecimal("123.450"));
    }

    @Test
    void cancelledEventIncrementsOnlyCancelledCount() {
        allowConsume();

        service.handle(event(BusinessEvent.ORDER_CANCELLED, Instant.parse("2026-11-09T02:00:00Z"),
                payload(Map.of("quantity", "5", "limitPrice", "9.5"))));

        TradeStatDelta delta = capturedDelta();
        assertThat(delta.cancelledCount()).isEqualTo(1);
        assertThat(delta.filledCount()).isZero();
        assertThat(delta.placedCount()).isZero();
    }

    @Test
    void alreadyConsumedEventIsNotCountedAgain() {
        when(repository.insertConsumed(CONSUMER_GROUP, "order:1:filled")).thenReturn(0);

        service.handle(event(BusinessEvent.ORDER_FILLED, Instant.parse("2026-11-09T02:00:00Z"),
                payload(Map.of("quantity", "10", "price", "12.345"))));

        verify(repository, never()).accumulate(anyInt(), any(), anyString(), any());
    }

    @Test
    void unknownEventTypeIsIgnoredWithoutTouchingTheLedger() {
        service.handle(event("SomethingElse", Instant.parse("2026-11-09T02:00:00Z"), Map.of("userId", USER_ID)));

        verifyNoInteractions(repository);
    }

    @Test
    void eventWithoutUserIdIsNotMarkedConsumed() {
        service.handle(event(BusinessEvent.ORDER_FILLED, Instant.parse("2026-11-09T02:00:00Z"),
                Map.of("symbol", SYMBOL, "quantity", "10", "price", "12.345")));

        verifyNoInteractions(repository);
    }

    @Test
    void filledEventWithoutPriceIsNotMarkedConsumed() {
        service.handle(event(BusinessEvent.ORDER_FILLED, Instant.parse("2026-11-09T02:00:00Z"),
                payload(Map.of("quantity", "10"))));

        verifyNoInteractions(repository);
    }

    @Test
    void malformedQuantityIsSkippedInsteadOfFailingTheWholeBatch() {
        service.handle(event(BusinessEvent.ORDER_FILLED, Instant.parse("2026-11-09T02:00:00Z"),
                payload(Map.of("quantity", "10", "price", "abc"))));

        verifyNoInteractions(repository);
    }

    @Test
    void malformedUserIdIsSkippedInsteadOfFailingTheWholeBatch() {
        service.handle(event(BusinessEvent.ORDER_PLACED, Instant.parse("2026-11-09T02:00:00Z"),
                payload(Map.of("userId", "not-a-number"))));

        verifyNoInteractions(repository);
    }

    @Test
    void eventWithoutOccurredAtIsNotMarkedConsumed() {
        service.handle(new BusinessEvent("order:1:placed", BusinessEvent.ORDER_PLACED, "order", "1", null, 1,
                payload(Map.of("quantity", "10"))));

        verifyNoInteractions(repository);
    }

    @Test
    void tooLongSymbolIsNotMarkedConsumed() {
        service.handle(event(BusinessEvent.ORDER_PLACED, Instant.parse("2026-11-09T02:00:00Z"),
                payload(Map.of("symbol", "0123456789ABCDEFG", "quantity", "10"))));

        verifyNoInteractions(repository);
    }

    @Test
    void statDateFollowsTheMarketZoneNotUtc() {
        allowConsume();

        // 上海时间 2026-11-10 01:30，UTC 还是 11-09：统计日必须按上海算
        service.handle(event(BusinessEvent.ORDER_FILLED, Instant.parse("2026-11-09T17:30:00Z"),
                payload(Map.of("quantity", "10", "price", "12.345"))));

        ArgumentCaptor<TradeStatDelta> captor = ArgumentCaptor.forClass(TradeStatDelta.class);
        verify(repository).accumulate(eq(USER_ID), eq(LocalDate.of(2026, 11, 10)), eq(SYMBOL), captor.capture());
        assertThat(captor.getValue().filledCount()).isEqualTo(1);
    }

    @Test
    void defaultRangeCoversTheLastSevenDaysEndingToday() {
        when(repository.findByUser(anyInt(), any(), any())).thenReturn(List.of());

        service.list(USER_ID, null, null);

        verify(repository).findByUser(USER_ID, LocalDate.now(SHANGHAI).minusDays(6), LocalDate.now(SHANGHAI));
    }

    @Test
    void explicitRangeIsPassedThroughIncludingBothEnds() {
        when(repository.findByUser(anyInt(), any(), any())).thenReturn(List.of());

        service.list(USER_ID, LocalDate.of(2026, 1, 1), LocalDate.of(2026, 1, 3));

        verify(repository).findByUser(USER_ID, LocalDate.of(2026, 1, 1), LocalDate.of(2026, 1, 3));
    }

    @Test
    void reversedRangeReturnsNothingWithoutQuerying() {
        assertThat(service.list(USER_ID, LocalDate.of(2026, 1, 3), LocalDate.of(2026, 1, 1))).isEmpty();

        verifyNoInteractions(repository);
    }

    private void allowConsume() {
        when(repository.insertConsumed(eq(CONSUMER_GROUP), anyString())).thenReturn(1);
    }

    private TradeStatDelta capturedDelta() {
        ArgumentCaptor<TradeStatDelta> captor = ArgumentCaptor.forClass(TradeStatDelta.class);
        verify(repository).accumulate(eq(USER_ID), any(), eq(SYMBOL), captor.capture());
        return captor.getValue();
    }

    private static BusinessEvent event(String eventType, Instant occurredAt, Map<String, Object> payload) {
        return new BusinessEvent("order:1:" + eventType, eventType, "order", "1", occurredAt, 1, payload);
    }

    /** 事件 payload 里 userId 和 symbol 是必填项，各个测试只关心自己要覆盖的字段。 */
    private static Map<String, Object> payload(Map<String, Object> extra) {
        Map<String, Object> payload = new HashMap<>();
        payload.put("userId", USER_ID);
        payload.put("symbol", SYMBOL);
        payload.putAll(extra);
        return payload;
    }
}
