package com.xinwei.kurumistock.stats;

import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.messaging.outbox.OutboxPublisher;
import com.xinwei.kurumistock.service.PendingOrderService;
import com.xinwei.kurumistock.service.TradeOrderService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.time.Duration;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 两个消费组同时消费真实 RocketMQ 的端到端验证（ADR 0021，workflow ②）：下单 → outbox_event →
 * 发布 → 通知组写通知、统计组写 {@code user_trade_stat}，两边各用各的消费组和账本。
 * <p>
 * 默认跳过，设置 {@code ROCKETMQ_NAME_SERVER} 指向可用的 namesrv 才运行（例如
 * {@code docker compose --profile messaging up -d} 后的 localhost:9876）。每次用唯一的 topic 和组名，
 * 不污染已有数据；测试方法不开事务，事件必须真正提交后消费者才能看到。
 */
@SpringBootTest
@EnabledIfEnvironmentVariable(named = "ROCKETMQ_NAME_SERVER", matches = ".+")
class StatsConsumerIT extends IntegrationTest {

    private static final String STOCK = "MQST01";
    // RocketMQ 的 topic/组名只允许 %|a-zA-Z0-9_-，不能带点；每次运行用唯一名字，不污染已有 topic 和组
    private static final String TOPIC = "business_event_stats_it_" + UUID.randomUUID().toString().replace("-", "");
    private static final String NOTIFICATION_GROUP =
            "kurumi_notification_it_" + UUID.randomUUID().toString().replace("-", "");
    private static final String STATS_GROUP = "kurumi_stats_it_" + UUID.randomUUID().toString().replace("-", "");
    private static final String PRODUCER_GROUP =
            "kurumi_business_event_stats_it_" + UUID.randomUUID().toString().replace("-", "");

    @DynamicPropertySource
    static void messaging(DynamicPropertyRegistry registry) {
        registry.add("app.messaging.events.enabled", () -> "true");
        registry.add("app.messaging.rocketmq.enabled", () -> "true");
        registry.add("app.messaging.rocketmq.name-server", () -> System.getenv("ROCKETMQ_NAME_SERVER"));
        registry.add("app.messaging.rocketmq.topic", () -> TOPIC);
        registry.add("app.messaging.rocketmq.consumer-group", () -> NOTIFICATION_GROUP);
        registry.add("app.messaging.rocketmq.stats-consumer-group", () -> STATS_GROUP);
        registry.add("app.messaging.rocketmq.producer-group", () -> PRODUCER_GROUP);
        registry.add("app.messaging.rocketmq.publish-delay-ms", () -> "200");
    }

    @Autowired TradeOrderService tradeOrderService;
    @Autowired PendingOrderService pendingOrderService;
    @Autowired OutboxPublisher outboxPublisher;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Value("${app.messaging.rocketmq.stats-consumer-group}") String statsConsumerGroup;
    @Value("${app.messaging.rocketmq.consumer-group}") String notificationConsumerGroup;

    /** 测试方法里新建的用户；{@link #cleanUp()} 按它清行。 */
    private int userId;

    @Test
    @Transactional(propagation = Propagation.NOT_SUPPORTED)
    void bothConsumerGroupsProcessTheSameEvents() throws Exception {
        userId = data.newUser().getUserId();
        data.asset(userId, "10000.00");
        data.quote(STOCK, "12.34");

        // 市价单只记 OrderFilled；限价单记 OrderPlaced，撤单再记 OrderCancelled
        tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("10"), Side.BUY);
        tradeOrderService.handleLimitOrder(userId, STOCK, new BigDecimal("4"), Side.BUY, new BigDecimal("9.99"));
        int pendingOrderId = jdbc.queryForObject(
                "SELECT pending_order_id FROM pending_orders WHERE user_id = ? AND stock_number = ?",
                Integer.class, userId, STOCK);
        pendingOrderService.updatePendingOrderStatus(pendingOrderId, userId, "cancelled");

        // test profile 不开定时任务，这里手动驱动发布器；事件已经提交，发布器能看到
        long deadline = System.nanoTime() + Duration.ofSeconds(60).toNanos();
        while (System.nanoTime() < deadline
                && !(publishedCount() == 3 && statsComplete(userId) && notificationCount(userId) == 2)) {
            outboxPublisher.publishPending();
            Thread.sleep(200);
        }

        assertThat(publishedCount()).as("三张单的三个事件都应该投递到 RocketMQ").isEqualTo(3);

        // 统计组：三个事件都消费，同一天同一个 symbol 累加进一行
        Map<String, Object> stat = jdbc.queryForMap(
                "SELECT placed_count, filled_count, cancelled_count, filled_quantity, filled_amount "
                        + "FROM user_trade_stat WHERE user_id = ?", userId);
        assertThat(stat.get("placed_count")).isEqualTo(1);
        assertThat(stat.get("filled_count")).isEqualTo(1);
        assertThat(stat.get("cancelled_count")).isEqualTo(1);
        assertThat((BigDecimal) stat.get("filled_quantity")).isEqualByComparingTo("10");
        assertThat((BigDecimal) stat.get("filled_amount")).isEqualByComparingTo("123.400");

        // 通知组：只订阅成交和撤单，OrderPlaced 不产生通知
        assertThat(notificationCount(userId)).isEqualTo(2);
        assertThat(jdbc.queryForList("SELECT title FROM user_notification WHERE user_id = ? ORDER BY notification_id",
                String.class, userId)).containsExactly("成交提醒", "撤单提醒");

        // 两个组各记各的 consumed_event 账本：统计组 3 条，通知组 2 条
        assertThat(ledgerCount(statsConsumerGroup)).isEqualTo(3);
        assertThat(ledgerCount(notificationConsumerGroup)).isEqualTo(2);
    }

    /**
     * 清掉这条测试自己写进消息侧四张表的行。topic 和两个组名每次都随机生成，所以不清也不会影响
     * 后续断言，但留下的行会让下一次排障看到对不上号的统计和历史事件，顺手删掉。
     * 用户、订单、成交这些行其它 IT 也不清，这里不替它们做主。
     */
    @AfterEach
    void cleanUp() {
        if (userId == 0) {
            return;
        }
        jdbc.update("DELETE FROM consumed_event WHERE consumer_group IN (?, ?)",
                statsConsumerGroup, notificationConsumerGroup);
        jdbc.update("DELETE FROM user_notification WHERE user_id = ?", userId);
        jdbc.update("DELETE FROM user_trade_stat WHERE user_id = ?", userId);
        jdbc.update("DELETE FROM outbox_event WHERE topic = ?", TOPIC);
    }

    private int publishedCount() {
        return jdbc.queryForObject(
                "SELECT count(*) FROM outbox_event WHERE topic = ? AND status = 'published'", Integer.class, TOPIC);
    }

    /** 统计行还没写出来时返回 false（queryForMap 在 0 行时会抛异常，轮询里不能用它）。 */
    private boolean statsComplete(int userId) {
        return Boolean.TRUE.equals(jdbc.queryForObject(
                "SELECT count(*) = 1 AND bool_and(placed_count = 1 AND filled_count = 1 AND cancelled_count = 1)"
                        + " FROM user_trade_stat WHERE user_id = ?",
                Boolean.class, userId));
    }

    private int notificationCount(int userId) {
        return jdbc.queryForObject("SELECT count(*) FROM user_notification WHERE user_id = ?", Integer.class, userId);
    }

    private int ledgerCount(String consumerGroup) {
        return jdbc.queryForObject("SELECT count(*) FROM consumed_event WHERE consumer_group = ?",
                Integer.class, consumerGroup);
    }
}
