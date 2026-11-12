package com.xinwei.kurumistock.stats;

import com.xinwei.kurumistock.messaging.EventDeliveryContract;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.annotation.DirtiesContext;

import java.util.UUID;

/** 和默认进程内传输继承同一份业务/故障测试，实际通过 RocketMQ broker 运行。 */
@EnabledIfEnvironmentVariable(named = "ROCKETMQ_NAME_SERVER", matches = ".+")
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class StatsConsumerIT extends EventDeliveryContract {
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

}
