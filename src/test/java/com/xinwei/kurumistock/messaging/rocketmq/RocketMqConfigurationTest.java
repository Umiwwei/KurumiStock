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
                100, 8, 1000L, Duration.ofDays(7));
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
