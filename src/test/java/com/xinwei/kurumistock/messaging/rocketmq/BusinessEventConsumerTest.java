package com.xinwei.kurumistock.messaging.rocketmq;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.config.TracePropagationTestSupport;
import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.messaging.BusinessEventHandler;
import org.apache.rocketmq.client.consumer.listener.ConsumeConcurrentlyStatus;
import org.apache.rocketmq.common.message.MessageExt;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;
import tools.jackson.databind.json.JsonMapper;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * 业务事件消费端的 trace 接续：不连 broker，直接构造 {@link BusinessEventConsumer}，喂一条 {@link MessageExt}，
 * 断言 handler 执行时 MDC 的 trace_id 等于消息用户属性里的 traceparent trace id（RocketMQ 用户属性名只能是
 * 字母数字，所以用 {@code traceparent}）。
 */
class BusinessEventConsumerTest {

    private static final String TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736";
    private static final String TRACE_PARENT = "00-" + TRACE_ID + "-00f067aa0ba902b7-01";

    private static final JsonMapper JSON = JsonMapper.builder().build();

    private final TracePropagation tracePropagation = TracePropagationTestSupport.newTracePropagation();

    @AfterEach
    void clearMdc() {
        MDC.clear();
    }

    @Test
    void handlerRunsWithMdcTraceIdFromMessageTraceParent() throws Exception {
        AtomicReference<String> mdcInHandler = new AtomicReference<>();
        BusinessEventConsumer consumer = consumer(event -> mdcInHandler.set(MDC.get("trace_id")));

        ConsumeConcurrentlyStatus status = consumer.consume(List.of(message(event(), TRACE_PARENT)));

        assertThat(status).isEqualTo(ConsumeConcurrentlyStatus.CONSUME_SUCCESS);
        assertThat(mdcInHandler.get()).as("handler 里的日志带消息的 trace id").isEqualTo(TRACE_ID);
        assertThat(MDC.get("trace_id")).as("消费完恢复线程原来的 MDC").isNull();
    }

    @Test
    void messageWithoutTraceParentStartsNewTrace() throws Exception {
        AtomicReference<String> mdcInHandler = new AtomicReference<>();
        BusinessEventConsumer consumer = consumer(event -> mdcInHandler.set(MDC.get("trace_id")));

        ConsumeConcurrentlyStatus status = consumer.consume(List.of(message(event(), null)));

        assertThat(status).isEqualTo(ConsumeConcurrentlyStatus.CONSUME_SUCCESS);
        assertThat(mdcInHandler.get()).matches("[0-9a-f]{32}").isNotEqualTo(TRACE_ID);
        assertThat(MDC.get("trace_id")).isNull();
    }

    @Test
    void malformedMessageIsReconsumedLaterAndMdcIsRestored() {
        BusinessEventConsumer consumer = consumer(event -> { });
        MessageExt malformed = message(event(), TRACE_PARENT);
        malformed.setBody("{not-json".getBytes(StandardCharsets.UTF_8));

        assertThat(consumer.consume(List.of(malformed))).isEqualTo(ConsumeConcurrentlyStatus.RECONSUME_LATER);
        assertThat(MDC.get("trace_id")).isNull();
    }

    @Test
    void handlerOfAnotherConsumerGroupIsNotInvoked() throws Exception {
        AtomicReference<BusinessEvent> notificationHandler = new AtomicReference<>();
        AtomicReference<BusinessEvent> statsHandler = new AtomicReference<>();
        BusinessEventConsumer consumer = new BusinessEventConsumer(properties(),
                RocketMqProperties.DEFAULT_CONSUMER_GROUP, "OrderFilled",
                List.of(handler(RocketMqProperties.DEFAULT_CONSUMER_GROUP, notificationHandler::set),
                        handler(RocketMqProperties.DEFAULT_STATS_CONSUMER_GROUP, statsHandler::set)),
                JSON, tracePropagation);

        ConsumeConcurrentlyStatus status = consumer.consume(List.of(message(event(), TRACE_PARENT)));

        assertThat(status).isEqualTo(ConsumeConcurrentlyStatus.CONSUME_SUCCESS);
        assertThat(notificationHandler.get()).as("本组 handler 执行").isNotNull();
        assertThat(statsHandler.get()).as("别的消费组的 handler 不能执行：否则会用错组名写 consumed_event 账本").isNull();
    }

    @Test
    void consumerGroupWithoutAnyHandlerFailsFast() {
        assertThatThrownBy(() -> new BusinessEventConsumer(properties(),
                RocketMqProperties.DEFAULT_STATS_CONSUMER_GROUP, "OrderPlaced",
                List.of(handler(RocketMqProperties.DEFAULT_CONSUMER_GROUP, event -> { })), JSON, tracePropagation))
                .as("没有本组处理器的消费者会把事件静默确认掉，必须启动失败")
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining(RocketMqProperties.DEFAULT_STATS_CONSUMER_GROUP);
    }

    private BusinessEventConsumer consumer(java.util.function.Consumer<BusinessEvent> onEvent) {
        return new BusinessEventConsumer(properties(), RocketMqProperties.DEFAULT_CONSUMER_GROUP, "OrderFilled",
                List.of(handler(RocketMqProperties.DEFAULT_CONSUMER_GROUP, onEvent)), JSON, tracePropagation);
    }

    private static BusinessEventHandler handler(String consumerGroup, java.util.function.Consumer<BusinessEvent> onEvent) {
        return new BusinessEventHandler() {
            @Override
            public String consumerGroup() {
                return consumerGroup;
            }

            @Override
            public boolean supports(String eventType) {
                return BusinessEvent.ORDER_FILLED.equals(eventType);
            }

            @Override
            public void handle(BusinessEvent event) {
                onEvent.accept(event);
            }
        };
    }

    private static RocketMqProperties properties() {
        return new RocketMqProperties(false, "localhost:9876", "business_event_v1", "kurumi-test-producer",
                RocketMqProperties.DEFAULT_CONSUMER_GROUP, "OrderFilled || OrderCancelled", true, true,
                RocketMqProperties.DEFAULT_STATS_CONSUMER_GROUP, "OrderPlaced || OrderFilled || OrderCancelled",
                100, 8, 1000L, Duration.ofDays(7), Duration.ofDays(7));
    }

    private MessageExt message(BusinessEvent event, String traceParent) {
        MessageExt message = new MessageExt();
        message.setTopic("business_event_v1");
        message.setKeys(event.eventId());
        message.setMsgId("msg-" + event.eventId());
        message.setBody(JSON.writeValueAsString(event).getBytes(StandardCharsets.UTF_8));
        if (traceParent != null) {
            message.putUserProperty(TracePropagation.TRACEPARENT, traceParent);
        }
        return message;
    }

    private static BusinessEvent event() {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("orderId", 7);
        payload.put("userId", 1);
        payload.put("symbol", "000001");
        payload.put("side", "buy");
        payload.put("orderType", "market");
        payload.put("quantity", 10);
        payload.put("price", new BigDecimal("12.340"));
        return new BusinessEvent("order:7:filled", BusinessEvent.ORDER_FILLED, BusinessEvent.AGGREGATE_TYPE_ORDER, "7",
                Instant.parse("2026-01-01T00:00:00Z"), 1, payload);
    }
}
