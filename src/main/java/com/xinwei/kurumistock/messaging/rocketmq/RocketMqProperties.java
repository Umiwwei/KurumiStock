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
 * @param subscription       通知消费者订阅的事件类型（RocketMQ tag 表达式）
 * @param consumerEnabled    是否启动通知消费者（只发布事件、不消费时可以关）
 * @param statsConsumerEnabled 是否启动统计消费者（第二个消费组，默认开）
 * @param statsConsumerGroup 统计消费者组，同时写进 consumed_event.consumer_group；和通知组必须是两个组
 * @param statsSubscription  统计消费者订阅的事件类型；OrderPlaced 只有这个组消费
 * @param publisherBatchSize 发布器每轮最多取多少条
 * @param maxAttempts        发送失败的最大自动重试次数；超过后只记错误日志，等人工处理
 * @param publishDelayMs     发布器两轮之间的间隔（毫秒），也作为 @Scheduled 的 fixedDelay
 * @param publishedRetention 已发布事件保留多久（排障用），过期由发布器顺手清理
 * @param consumedRetention  consumed_event 去重记录保留多久；必须比「同一事件还可能被再投递」的窗口长
 *                           （broker 消息保留期默认 72 小时），过期由 {@link ConsumedEventPurger} 清理
 */
@ConfigurationProperties("app.messaging.rocketmq")
public record RocketMqProperties(@DefaultValue("false") boolean enabled,
                                 @DefaultValue("localhost:9876") String nameServer,
                                 @DefaultValue("business_event_v1") String topic,
                                 @DefaultValue("kurumi-business-event-producer") String producerGroup,
                                 @DefaultValue(DEFAULT_CONSUMER_GROUP) String consumerGroup,
                                 @DefaultValue("OrderFilled || OrderCancelled") String subscription,
                                 @DefaultValue("true") boolean consumerEnabled,
                                 @DefaultValue("true") boolean statsConsumerEnabled,
                                 @DefaultValue(DEFAULT_STATS_CONSUMER_GROUP) String statsConsumerGroup,
                                 @DefaultValue("OrderPlaced || OrderFilled || OrderCancelled") String statsSubscription,
                                 @DefaultValue("100") int publisherBatchSize,
                                 @DefaultValue("8") int maxAttempts,
                                 @DefaultValue("1000") long publishDelayMs,
                                 @DefaultValue("7d") Duration publishedRetention,
                                 @DefaultValue("7d") Duration consumedRetention) {

    /** 默认通知消费组，也是 {@code app.messaging.rocketmq.consumer-group} 的默认值。 */
    public static final String DEFAULT_CONSUMER_GROUP = "kurumi-notification-consumer";
    /** 默认统计消费组（第二个消费组），也是 {@code app.messaging.rocketmq.stats-consumer-group} 的默认值。 */
    public static final String DEFAULT_STATS_CONSUMER_GROUP = "kurumi-stats-consumer";

    /** consumed_event 保留期的下限，见 {@link #validate()}。 */
    static final Duration MIN_CONSUMED_RETENTION = Duration.ofDays(1);

    /** RocketMQ 的 topic / group 名只允许这些字符，点号会让客户端在发送时才报错。 */
    private static final Pattern NAME_PATTERN = Pattern.compile("[%|a-zA-Z0-9_-]+");

    /**
     * 启动时校验 topic、producer group、两个 consumer group 与订阅表达式：名字不合法时 RocketMQ 客户端要到
     * 发送/订阅时才报错，那样事件会在 Outbox 里越积越多。这里提前失败并给出配置项名字。
     * <p>
     * 统计组只在启用时校验：关掉统计消费者时它的组名和订阅都不会被使用。
     */
    public void validate() {
        validateName("app.messaging.rocketmq.topic", topic);
        validateName("app.messaging.rocketmq.producer-group", producerGroup);
        validateName("app.messaging.rocketmq.consumer-group", consumerGroup);
        requireText("app.messaging.rocketmq.subscription", subscription);
        if (statsConsumerEnabled) {
            validateName("app.messaging.rocketmq.stats-consumer-group", statsConsumerGroup);
            requireText("app.messaging.rocketmq.stats-subscription", statsSubscription);
            // 两个组必须是两个 RocketMQ 消费组：组名一样时两个消费者会共用一个 offset 和一份
            // consumed_event 账本，先跑到的 handler 把事件标成已消费，另一个 handler 从此再也看不到它，
            // 表现是统计或通知静默少掉。这种误配在启动阶段就能发现，不要等业务数据对不上。
            if (consumerGroup.equals(statsConsumerGroup)) {
                throw new IllegalStateException("app.messaging.rocketmq.stats-consumer-group 不能和 "
                        + "app.messaging.rocketmq.consumer-group 相同：" + statsConsumerGroup);
            }
        }
        requirePositive("app.messaging.rocketmq.publisher-batch-size", publisherBatchSize);
        requirePositive("app.messaging.rocketmq.max-attempts", maxAttempts);
        requirePositive("app.messaging.rocketmq.publish-delay-ms", publishDelayMs);
        if (publishedRetention == null || publishedRetention.isNegative()) {
            throw new IllegalStateException("app.messaging.rocketmq.published-retention 不能为负：" + publishedRetention);
        }
        // 去重记录删早了，broker 再投一次同一个事件就会被当成新事件，通知重复、统计多算；
        // 小于一天基本就是写错了单位，直接拒绝
        if (consumedRetention == null || consumedRetention.compareTo(MIN_CONSUMED_RETENTION) < 0) {
            throw new IllegalStateException("app.messaging.rocketmq.consumed-retention 不能小于 "
                    + MIN_CONSUMED_RETENTION + "：" + consumedRetention);
        }
    }

    /** 取值为 0 会让发布器要么取不到事件、要么永远跳过重试，启动时直接失败。 */
    private static void requirePositive(String key, long value) {
        if (value <= 0) {
            throw new IllegalStateException(key + " 必须大于 0：" + value);
        }
    }

    /** 订阅表达式为空的话 consumer.subscribe 会在启动时才抛异常。 */
    private static void requireText(String key, String value) {
        if (value == null || value.isBlank()) {
            throw new IllegalStateException(key + " 不能为空");
        }
    }

    private static void validateName(String key, String value) {
        if (value == null || !NAME_PATTERN.matcher(value).matches()) {
            throw new IllegalStateException(key + " 不合法：" + value
                    + "（RocketMQ 只允许字母、数字、下划线、连字符、竖线和百分号，不能有点号）");
        }
    }
}
