package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;

/**
 * SSE 推送的时序（ADR 0023）——这块是这次改动的核心价值，必须钉住两条：
 * 提交后才推；事务回滚一条都不推。
 * <p>
 * 测试类本身是 {@code @Transactional}（整个测试完回滚），所以每段要观察提交行为的代码都放进
 * {@code REQUIRES_NEW} 事务里单独提交，用户也必须在那个事务里建好，否则内层事务看不到外层的用户行。
 * {@code NotificationStreamService} 用 {@code @MockitoSpyBean} 替换成真实实现的间谍，只记录调用。
 */
class NotificationPushIT extends IntegrationTest {

    @Autowired NotificationService notificationService;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Autowired PlatformTransactionManager transactionManager;
    @MockitoSpyBean NotificationStreamService streamService;

    int userId;

    @BeforeEach
    void setUp() {
        committed(() -> userId = data.newUser().getUserId());
        clearInvocations(streamService);
    }

    @Test
    void committedEventIsPushedExactlyOnceEvenWhenDeliveredTwice() {
        String eventId = "it:push:" + UUID.randomUUID();

        committed(() -> {
            notificationService.handle(filledEvent(eventId));
            notificationService.handle(filledEvent(eventId)); // 同一 eventId 重投
        });

        assertThat(countByEventId(eventId)).as("重投不产生第二条通知").isEqualTo(1);
        verify(streamService, times(1)).publish(eq(userId), eq(eventId), any(NotificationDto.class));
    }

    @Test
    void rolledBackEventPushesNothing() {
        String eventId = "it:push:" + UUID.randomUUID();

        rolledBack(() -> notificationService.handle(filledEvent(eventId)));

        assertThat(countByEventId(eventId)).as("回滚后数据库里没有通知").isZero();
        verify(streamService, never()).publish(anyInt(), anyString(), any());
    }

    @Test
    void pushFailureDoesNotBreakTheConsumerTransaction() {
        String eventId = "it:push:" + UUID.randomUUID();
        doThrow(new IllegalStateException("连接池炸了"))
                .when(streamService).publish(anyInt(), anyString(), any(NotificationDto.class));

        committed(() -> notificationService.handle(filledEvent(eventId)));

        assertThat(countByEventId(eventId)).as("推送失败不能让通知回滚").isEqualTo(1);
    }

    private int countByEventId(String eventId) {
        return jdbc.queryForObject("SELECT count(*) FROM user_notification WHERE user_id = ? AND event_id = ?",
                Integer.class, userId, eventId);
    }

    private void committed(Runnable body) {
        inNewTransaction(body, false);
    }

    private void rolledBack(Runnable body) {
        inNewTransaction(body, true);
    }

    private void inNewTransaction(Runnable body, boolean rollbackOnly) {
        TransactionTemplate template = new TransactionTemplate(transactionManager);
        template.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        template.executeWithoutResult(status -> {
            if (rollbackOnly) {
                status.setRollbackOnly();
            }
            body.run();
        });
    }

    private BusinessEvent filledEvent(String eventId) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("orderId", 10);
        payload.put("pendingOrderId", null);
        payload.put("userId", userId);
        payload.put("symbol", "000001");
        payload.put("side", "buy");
        payload.put("orderType", "market");
        payload.put("quantity", 10);
        payload.put("price", new BigDecimal("12.340"));
        return new BusinessEvent(eventId, BusinessEvent.ORDER_FILLED, BusinessEvent.AGGREGATE_TYPE_ORDER, "10",
                Instant.now(), 1, payload);
    }
}
