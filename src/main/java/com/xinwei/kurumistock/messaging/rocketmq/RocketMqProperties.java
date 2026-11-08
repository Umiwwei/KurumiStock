package com.xinwei.kurumistock.messaging.rocketmq;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

import java.time.Duration;
import java.util.regex.Pattern;

/**
 * {@code app.messaging.rocketmq.*}（ADR 0021），默认值对齐 application.properties「消息」段。
 * <p>
 * 不用 rocketmq-spring-boot-starter：它绑 Spring Boot 2.7 / Spring 5.3，和本项目的 Boot 4.1 不兼容，
 * 所以客户端、发布器、消费者全部手写装配。
 *
 * @param enabled            是否创建 RocketMQ 客户端（transport/发布器/消费者）；默认关闭
 * @param nameServer         namesrv 地址，host:port
 * @param topic              业务事件 topic
 * @param producerGroup      发布者组
 * @param consumerGroup      通知消费者组，同时写进 consumed_event.consumer_group
 * @param consumerEnabled    是否启动消费者（只发布事件、不消费时可以关）
 * @param publisherBatchSize 发布器每轮最多取多少条
 * @param maxAttempts        发送失败的最大自动重试次数；超过后只记错误日志，等人工处理
 * @param publishDelayMs     发布器两轮之间的间隔（毫秒），也作为 @Scheduled 的 fixedDelay
 * @param publishedRetention 已发布事件保留多久（排障用），过期由发布器顺手清理
 */
@ConfigurationProperties("app.messaging.rocketmq")
public record RocketMqProperties(@DefaultValue("false") boolean enabled,
                                 @DefaultValue("localhost:9876") String nameServer,
                                 @DefaultValue("business_event_v1") String topic,
                                 @DefaultValue("kurumi-business-event-producer") String producerGroup,
                                 @DefaultValue("kurumi-notification-consumer") String consumerGroup,
                                 @DefaultValue("true") boolean consumerEnabled,
                                 @DefaultValue("100") int publisherBatchSize,
                                 @DefaultValue("8") int maxAttempts,
                                 @DefaultValue("1000") long publishDelayMs,
                                 @DefaultValue("7d") Duration publishedRetention) {

    /** RocketMQ 的 topic / group 名只允许这些字符，点号会让客户端在发送时才报错。 */
    private static final Pattern NAME_PATTERN = Pattern.compile("[%|a-zA-Z0-9_-]+");

    /**
     * 启动时校验 topic、producer group、consumer group：名字不合法时 RocketMQ 客户端要到发送/订阅时才报错，
     * 那样事件会在 Outbox 里越积越多。这里提前失败并给出配置项名字。
     */
    public void validate() {
        validateName("app.messaging.rocketmq.topic", topic);
        validateName("app.messaging.rocketmq.producer-group", producerGroup);
        validateName("app.messaging.rocketmq.consumer-group", consumerGroup);
        requirePositive("app.messaging.rocketmq.publisher-batch-size", publisherBatchSize);
        requirePositive("app.messaging.rocketmq.max-attempts", maxAttempts);
        requirePositive("app.messaging.rocketmq.publish-delay-ms", publishDelayMs);
        if (publishedRetention == null || publishedRetention.isNegative()) {
            throw new IllegalStateException("app.messaging.rocketmq.published-retention 不能为负：" + publishedRetention);
        }
    }

    /** 取值为 0 会让发布器要么取不到事件、要么永远跳过重试，启动时直接失败。 */
    private static void requirePositive(String key, long value) {
        if (value <= 0) {
            throw new IllegalStateException(key + " 必须大于 0：" + value);
        }
    }

    private static void validateName(String key, String value) {
        if (value == null || !NAME_PATTERN.matcher(value).matches()) {
            throw new IllegalStateException(key + " 不合法：" + value
                    + "（RocketMQ 只允许字母、数字、下划线、连字符、竖线和百分号，不能有点号）");
        }
    }
}
