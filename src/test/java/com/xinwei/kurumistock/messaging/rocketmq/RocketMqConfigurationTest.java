package com.xinwei.kurumistock.messaging.rocketmq;

import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.messaging.BusinessEventHandler;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.SmartInitializingSingleton;

import java.time.Duration;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * 启动期消费组对齐检查（ADR 0021）：handler 声明的组必须有对应消费者，否则事件永远没人处理。
 * 直接调 {@code SmartInitializingSingleton} 的回调，不用起 Spring 上下文、不连 broker。
 */
class RocketMqConfigurationTest {

    private static final String NOTIFICATION_GROUP = RocketMqProperties.DEFAULT_CONSUMER_GROUP;
    private static final String STATS_GROUP = RocketMqProperties.DEFAULT_STATS_CONSUMER_GROUP;

    private final RocketMqConfiguration configuration = new RocketMqConfiguration(true, true);

    @Test
    void handlersOfBothConfiguredGroupsPassTheCheck() {
        SmartInitializingSingleton check = configuration.businessEventHandlerGroupCheck(
                properties(true, true), List.of(handler(NOTIFICATION_GROUP), handler(STATS_GROUP)));

        assertThatCode(check::afterSingletonsInstantiated).doesNotThrowAnyException();
    }

    @Test
    void handlerOfAnUnconfiguredGroupFailsFast() {
        SmartInitializingSingleton check = configuration.businessEventHandlerGroupCheck(
                properties(true, true), List.of(handler(NOTIFICATION_GROUP), handler("kurumi-typo-consumer")));

        assertThatThrownBy(check::afterSingletonsInstantiated)
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("kurumi-typo-consumer")
                .hasMessageContaining(NOTIFICATION_GROUP)
                .hasMessageContaining(STATS_GROUP);
    }

    @Test
    void handlerWithoutAGroupFailsFast() {
        SmartInitializingSingleton check = configuration.businessEventHandlerGroupCheck(
                properties(true, true), List.of(handler(null)));

        assertThatThrownBy(check::afterSingletonsInstantiated).isInstanceOf(IllegalStateException.class);
    }

    @Test
    void explicitlyDisabledStatsConsumerDoesNotFailTheCheck() {
        SmartInitializingSingleton check = configuration.businessEventHandlerGroupCheck(
                properties(true, false), List.of(handler(NOTIFICATION_GROUP), handler(STATS_GROUP)));

        assertThatCode(check::afterSingletonsInstantiated).doesNotThrowAnyException();
    }

    @Test
    void disabledConsumersDoNotFailTheCheck() {
        SmartInitializingSingleton check = configuration.businessEventHandlerGroupCheck(
                properties(false, false), List.of(handler(NOTIFICATION_GROUP), handler(STATS_GROUP)));

        assertThatCode(check::afterSingletonsInstantiated).doesNotThrowAnyException();
    }

    private static RocketMqProperties properties(boolean consumerEnabled, boolean statsConsumerEnabled) {
        return new RocketMqProperties(false, "localhost:9876", "business_event_v1", "kurumi-test-producer",
                NOTIFICATION_GROUP, "OrderFilled || OrderCancelled", consumerEnabled, statsConsumerEnabled,
                STATS_GROUP, "OrderPlaced || OrderFilled || OrderCancelled",
                100, 8, 1000L, Duration.ofDays(7), Duration.ofDays(7));
    }

    @Test
    void twoDistinctConsumerGroupsValidate() {
        assertThatCode(properties(true, true)::validate).doesNotThrowAnyException();
    }

    /**
     * 两个消费者用同一个组名时，它们会共用一个 offset 和一份 {@code consumed_event} 账本，
     * 先跑到的 handler 把事件标成已消费，另一个 handler 从此看不到它——统计或通知静默少掉。
     * 启动时必须直接失败并指出两个配置项。
     */
    @Test
    void statsConsumerSharingTheNotificationGroupFailsFast() {
        RocketMqProperties shared = new RocketMqProperties(false, "localhost:9876", "business_event_v1",
                "kurumi-test-producer", NOTIFICATION_GROUP, "OrderFilled || OrderCancelled", true, true,
                NOTIFICATION_GROUP, "OrderPlaced || OrderFilled || OrderCancelled",
                100, 8, 1000L, Duration.ofDays(7), Duration.ofDays(7));

        assertThatThrownBy(shared::validate)
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("app.messaging.rocketmq.stats-consumer-group")
                .hasMessageContaining("app.messaging.rocketmq.consumer-group");
    }

    /** 关掉统计消费者时它的组名不会被使用，配成同一个值不该拦启动。 */
    @Test
    void sharedGroupNameIsToleratedWhileTheStatsConsumerIsOff() {
        RocketMqProperties sharedButOff = new RocketMqProperties(false, "localhost:9876", "business_event_v1",
                "kurumi-test-producer", NOTIFICATION_GROUP, "OrderFilled || OrderCancelled", true, false,
                NOTIFICATION_GROUP, "OrderPlaced || OrderFilled || OrderCancelled",
                100, 8, 1000L, Duration.ofDays(7), Duration.ofDays(7));

        assertThatCode(sharedButOff::validate).doesNotThrowAnyException();
    }

    /** 去重记录删早了，重投的同一事件会被当成新事件：保留期小于一天直接拒绝。 */
    @Test
    void consumedRetentionShorterThanADayFailsFast() {
        RocketMqProperties tooShort = new RocketMqProperties(false, "localhost:9876", "business_event_v1",
                "kurumi-test-producer", NOTIFICATION_GROUP, "OrderFilled || OrderCancelled", true, true,
                STATS_GROUP, "OrderPlaced || OrderFilled || OrderCancelled",
                100, 8, 1000L, Duration.ofDays(7), Duration.ofHours(12));

        assertThatThrownBy(tooShort::validate)
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("app.messaging.rocketmq.consumed-retention");
    }

    private static BusinessEventHandler handler(String consumerGroup) {
        return new BusinessEventHandler() {
            @Override
            public String consumerGroup() {
                return consumerGroup;
            }

            @Override
            public boolean supports(String eventType) {
                return true;
            }

            @Override
            public void handle(BusinessEvent event) {
            }
        };
    }
}
