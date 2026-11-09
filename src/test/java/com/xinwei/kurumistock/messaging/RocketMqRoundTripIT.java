package com.xinwei.kurumistock.messaging;

import com.xinwei.kurumistock.messaging.outbox.OutboxPublisher;
import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.service.TradeOrderService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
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
 * 真实 RocketMQ 的端到端验证（ADR 0021）：下单 → outbox_event → 发布器投递 → 消费者写通知。
 * <p>
 * 默认跳过，设置 {@code ROCKETMQ_NAME_SERVER} 指向一个可用的 namesrv 才运行（例如
 * {@code docker compose --profile messaging up -d} 后的 localhost:9876）。每次用唯一的 topic 和消费组，
 * 不污染已有数据；测试方法不开事务，事件必须真正提交后消费者才能看到。
 */
@SpringBootTest
@EnabledIfEnvironmentVariable(named = "ROCKETMQ_NAME_SERVER", matches = ".+")
class RocketMqRoundTripIT extends IntegrationTest {

    private static final String STOCK = "MQRT01";
    // RocketMQ 的 topic/组名只允许 %|a-zA-Z0-9_-，不能带点；每次运行用唯一名字，不污染已有 topic
    private static final String TOPIC = "business_event_it_" + UUID.randomUUID().toString().replace("-", "");
    private static final String CONSUMER_GROUP = "kurumi_notification_it_" + UUID.randomUUID().toString().replace("-", "");
    private static final String PRODUCER_GROUP = "kurumi_business_event_it_" + UUID.randomUUID().toString().replace("-", "");

    @DynamicPropertySource
    static void messaging(DynamicPropertyRegistry registry) {
        registry.add("app.messaging.events.enabled", () -> "true");
        registry.add("app.messaging.rocketmq.enabled", () -> "true");
        registry.add("app.messaging.rocketmq.name-server", () -> System.getenv("ROCKETMQ_NAME_SERVER"));
        registry.add("app.messaging.rocketmq.topic", () -> TOPIC);
        registry.add("app.messaging.rocketmq.consumer-group", () -> CONSUMER_GROUP);
        registry.add("app.messaging.rocketmq.producer-group", () -> PRODUCER_GROUP);
        registry.add("app.messaging.rocketmq.publish-delay-ms", () -> "200");
    }

    @Autowired TradeOrderService tradeOrderService;
    @Autowired OutboxPublisher outboxPublisher;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;

    @Test
    @Transactional(propagation = Propagation.NOT_SUPPORTED)
    void marketOrderFilledEventBecomesNotification() throws Exception {
        int userId = data.newUser().getUserId();
        data.asset(userId, "10000.00");
        data.quote(STOCK, "12.34");

        tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("10"), Side.BUY);

        int orderId = jdbc.queryForObject("SELECT order_id FROM trade_orders WHERE user_id = ?", Integer.class, userId);
        String eventId = BusinessEvent.orderEventId(orderId, "filled");

        // test profile 不开定时任务，这里手动驱动发布器；事件已经提交，发布器能看到
        long publishDeadline = System.nanoTime() + Duration.ofSeconds(30).toNanos();
        while (System.nanoTime() < publishDeadline && !published(eventId)) {
            outboxPublisher.publishPending();
            Thread.sleep(100);
        }
        assertThat(published(eventId)).as("Outbox 发布器应把事件投递到 RocketMQ").isTrue();

        // 等消费者把通知写进数据库（推送消费是异步的）
        long consumeDeadline = System.nanoTime() + Duration.ofSeconds(30).toNanos();
        while (System.nanoTime() < consumeDeadline && notificationCount(userId) == 0) {
            Thread.sleep(200);
        }
        assertThat(notificationCount(userId)).as("RocketMQ 消费者应该写一条通知").isEqualTo(1);

        Map<String, Object> row = jdbc.queryForMap(
                "SELECT type, title, content FROM user_notification WHERE user_id = ?", userId);
        assertThat(row.get("type")).isEqualTo("ORDER_FILLED");
        assertThat(row.get("title")).isEqualTo("成交提醒");
        assertThat((String) row.get("content")).contains("买入").contains(STOCK).contains("12.340");
    }

    private boolean published(String eventId) {
        // 事件不存在时 queryForObject 返回 null，直接拆箱会 NPE，断言信息也就丢了
        return Boolean.TRUE.equals(jdbc.queryForObject(
                "SELECT status = 'published' FROM outbox_event WHERE event_id = ?", Boolean.class, eventId));
    }

    private int notificationCount(int userId) {
        return jdbc.queryForObject("SELECT count(*) FROM user_notification WHERE user_id = ?", Integer.class, userId);
    }
}
