package com.xinwei.kurumistock.messaging;

import com.xinwei.kurumistock.messaging.outbox.OutboxPublisher;
import com.xinwei.kurumistock.messaging.outbox.OutboxRepository;
import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.notification.NotificationEventHandler;
import com.xinwei.kurumistock.stats.StatisticsEventHandler;
import com.xinwei.kurumistock.service.PendingOrderService;
import com.xinwei.kurumistock.service.TradeOrderService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import tools.jackson.databind.json.JsonMapper;

import java.math.BigDecimal;
import java.time.Duration;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.Mockito.timeout;
import static org.mockito.Mockito.verify;

/** 同一份业务与故障断言分别经默认进程内传输、真实 RocketMQ 运行。方法不开外层事务，验证真实提交。 */
@Transactional(propagation = Propagation.NOT_SUPPORTED)
public abstract class EventDeliveryContract extends IntegrationTest {
    @Autowired TradeOrderService orders;
    @Autowired PendingOrderService pending;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Autowired EventTransport transport;
    @Autowired OutboxRepository repository;
    @Autowired OutboxPublisher publisher;
    @Autowired PlatformTransactionManager transactions;
    @Autowired JsonMapper json;
    @MockitoSpyBean StatisticsEventHandler statistics;
    @MockitoSpyBean NotificationEventHandler notifications;

    private int userId;

    @BeforeEach
    void prepareOrderEvents() {
        userId = data.newUser().getUserId();
        data.asset(userId, "10000.00");
        data.quote("EVCT01", "12.34");
        orders.handleMarketOrder(userId, "EVCT01", BigDecimal.TEN, Side.BUY);
        int id = orders.handleLimitOrder(userId, "EVCT01", new BigDecimal("4"), Side.BUY,
                new BigDecimal("9.99"), "delivery-contract");
        pending.updatePendingOrderStatus(id, userId, "cancelled");
    }

    @AfterEach
    void removeOwnEvents() {
        jdbc.update("DELETE FROM consumed_event WHERE event_id IN "
                + "(SELECT event_id FROM outbox_event WHERE payload->'payload'->>'userId' = ?)", "" + userId);
        jdbc.update("DELETE FROM outbox_event WHERE payload->'payload'->>'userId' = ?", "" + userId);
        jdbc.update("DELETE FROM user_notification WHERE user_id = ?", userId);
        jdbc.update("DELETE FROM user_trade_stat WHERE user_id = ?", userId);
    }

    @Test
    void bothConsumerGroupsProcessTheSameEvents() throws Exception {
        publisher.publishPending();
        awaitEffects();
        assertEffects();
        assertThat(publishedCount()).isEqualTo(3);
    }

    @Test
    void committedEventsSurviveUntilANewPublisherDispatchesThem() throws Exception {
        assertThat(publishedCount()).isZero();
        assertThat(notificationCount()).isZero();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_trade_stat WHERE user_id = ?",
                Integer.class, userId)).isZero();
        // 业务事务已提交，模拟进程在分发前退出；新发布器只依靠持久化 Outbox 恢复。
        newPublisher(transport).publishPending();
        awaitEffects();
        assertEffects();
    }

    @Test
    void anExpiredClaimIsRecoveredByANewPublisher() throws Exception {
        new org.springframework.transaction.support.TransactionTemplate(transactions).execute(status ->
                repository.claimBatch(100, Duration.ofMinutes(10), 8));
        newPublisher(transport).publishPending();
        assertThat(publishedCount()).isZero();
        jdbc.update("UPDATE outbox_event SET next_attempt_at = clock_timestamp() - interval '1 second' "
                + "WHERE payload->'payload'->>'userId' = ?", "" + userId);
        newPublisher(transport).publishPending();
        awaitEffects();
        assertEffects();
    }

    @Test
    void processedButUnmarkedEventsCanBeRetriedWithoutRepeatingEffects() throws Exception {
        EventTransport lostAcknowledgement = (event, parent) -> {
            transport.publish(event, parent);
            // 模拟处理器已提交、发布器尚未标记时断开；已提交的效果不能被 markFailed 回滚。
            throw new IllegalStateException("故障注入：处理成功但确认丢失");
        };
        newPublisher(lostAcknowledgement).publishPending();
        awaitEffects();
        assertThat(publishedCount()).isZero();
        assertThat(jdbc.queryForObject("SELECT min(attempts) FROM outbox_event "
                + "WHERE payload->'payload'->>'userId' = ?", Integer.class, "" + userId)).isEqualTo(1);
        jdbc.update("UPDATE outbox_event SET next_attempt_at = clock_timestamp() - interval '1 second' "
                + "WHERE payload->'payload'->>'userId' = ?", "" + userId);
        newPublisher(transport).publishPending();
        awaitEffects();
        assertEffects();
        assertThat(publishedCount()).isEqualTo(3);
    }

    @Test
    void duplicateDispatchDoesNotRepeatEitherConsumersEffects() throws Exception {
        publisher.publishPending();
        awaitEffects();
        List<BusinessEvent> events = events();
        for (BusinessEvent event : events) {
            transport.publish(event, null);
            transport.publish(event, null);
        }
        // 等两组确实都收到每次重投，而不是靠固定等待后断言「暂时还没出现重复」。
        for (BusinessEvent event : events) {
            verify(statistics, timeout(60000).atLeast(3))
                    .handle(argThat(actual -> event.eventId().equals(actual.eventId())));
            if (notifications.supports(event.eventType())) {
                verify(notifications, timeout(60000).atLeast(3))
                        .handle(argThat(actual -> event.eventId().equals(actual.eventId())));
            }
        }
        assertEffects();
    }

    private OutboxPublisher newPublisher(EventTransport selected) {
        return new OutboxPublisher(repository, selected, json, transactions, 100, 8, Duration.ofDays(7));
    }

    private List<BusinessEvent> events() {
        return jdbc.queryForList("SELECT payload::text FROM outbox_event "
                        + "WHERE payload->'payload'->>'userId' = ?", String.class, "" + userId)
                .stream().map(text -> json.readValue(text, BusinessEvent.class)).toList();
    }

    private int publishedCount() {
        return jdbc.queryForObject("SELECT count(*) FROM outbox_event WHERE status = 'published' "
                + "AND payload->'payload'->>'userId' = ?", Integer.class, "" + userId);
    }

    private int notificationCount() {
        return jdbc.queryForObject("SELECT count(*) FROM user_notification WHERE user_id = ?", Integer.class, userId);
    }

    private void awaitEffects() throws InterruptedException {
        long deadline = System.nanoTime() + Duration.ofSeconds(60).toNanos();
        while (System.nanoTime() < deadline) {
            Integer count = jdbc.queryForObject("SELECT coalesce(sum(placed_count + filled_count + cancelled_count), 0) "
                    + "FROM user_trade_stat WHERE user_id = ?", Integer.class, userId);
            if (notificationCount() == 2 && count != null && count == 3) {
                return;
            }
            Thread.sleep(100);
        }
        assertEffects();
    }

    private void assertEffects() {
        assertThat(notificationCount()).isEqualTo(2);
        assertThat(jdbc.queryForList("SELECT title FROM user_notification WHERE user_id = ?", String.class, userId))
                .containsExactlyInAnyOrder("成交提醒", "撤单提醒");
        Map<String, Object> stat = jdbc.queryForMap("SELECT * FROM user_trade_stat WHERE user_id = ?", userId);
        assertThat(stat.get("placed_count")).isEqualTo(1);
        assertThat(stat.get("filled_count")).isEqualTo(1);
        assertThat(stat.get("cancelled_count")).isEqualTo(1);
        assertThat((BigDecimal) stat.get("filled_quantity")).isEqualByComparingTo("10");
        assertThat((BigDecimal) stat.get("filled_amount")).isEqualByComparingTo("123.400");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM consumed_event WHERE event_id IN "
                + "(SELECT event_id FROM outbox_event WHERE payload->'payload'->>'userId' = ?)",
                Integer.class, "" + userId)).isEqualTo(5);
    }
}
