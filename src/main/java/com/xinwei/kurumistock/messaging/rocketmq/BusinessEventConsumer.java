package com.xinwei.kurumistock.messaging.rocketmq;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.messaging.BusinessEventHandler;
import org.apache.rocketmq.client.consumer.DefaultMQPushConsumer;
import org.apache.rocketmq.client.consumer.listener.ConsumeConcurrentlyStatus;
import org.apache.rocketmq.client.consumer.listener.MessageListenerConcurrently;
import org.apache.rocketmq.client.exception.MQClientException;
import org.apache.rocketmq.common.consumer.ConsumeFromWhere;
import org.apache.rocketmq.common.message.MessageExt;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.SmartLifecycle;
import tools.jackson.databind.json.JsonMapper;

import java.util.List;

/**
 * 业务事件消费者（ADR 0021）：推送模式、并发监听，只订阅通知需要的事件类型。
 * <p>
 * 每批消息逐条解析 {@link BusinessEvent}，遍历注入的 {@link BusinessEventHandler}，{@code supports} 为 true 的处理。
 * 全部成功返回 CONSUME_SUCCESS；任何一条失败返回 RECONSUME_LATER，由 broker 重新投递（处理器必须幂等）。
 * <p>
 * 新消费组从最早的消息开始消费（CONSUME_FROM_FIRST_OFFSET），避免上线前已经发布的事件漏掉。
 */
public class BusinessEventConsumer implements SmartLifecycle {

    private static final Logger log = LoggerFactory.getLogger(BusinessEventConsumer.class);
    /** 通知只需要成交和撤单；下单事件不产生通知。 */
    static final String SUBSCRIPTION = "OrderFilled || OrderCancelled";

    private final RocketMqProperties properties;
    private final List<BusinessEventHandler> handlers;
    private final JsonMapper json;
    private final TracePropagation tracePropagation;
    private final DefaultMQPushConsumer consumer;
    private volatile boolean running;

    public BusinessEventConsumer(RocketMqProperties properties, List<BusinessEventHandler> handlers, JsonMapper json,
                                 TracePropagation tracePropagation) {
        properties.validate();
        this.properties = properties;
        this.handlers = handlers;
        this.json = json;
        this.tracePropagation = tracePropagation;
        this.consumer = new DefaultMQPushConsumer(properties.consumerGroup());
        this.consumer.setNamesrvAddr(properties.nameServer());
        this.consumer.setConsumeFromWhere(ConsumeFromWhere.CONSUME_FROM_FIRST_OFFSET);
    }

    @Override
    public void start() {
        if (running) {
            return;
        }
        try {
            consumer.subscribe(properties.topic(), SUBSCRIPTION);
            consumer.registerMessageListener((MessageListenerConcurrently) (messages, context) -> consume(messages));
            consumer.start();
            running = true;
            log.info("RocketMQ 通知消费者已启动：namesrv={} topic={} tags={} consumerGroup={}", properties.nameServer(),
                    properties.topic(), SUBSCRIPTION, properties.consumerGroup());
        } catch (MQClientException e) {
            throw new IllegalStateException("RocketMQ 消费者启动失败：namesrv=" + properties.nameServer()
                    + " consumerGroup=" + properties.consumerGroup(), e);
        }
    }

    /**
     * 处理一批消息。每条消息从用户属性里的 traceparent 接续 trace，span/MDC 的作用域只包住这一条的处理，
     * 处理完立刻恢复（下一条消息可能属于别的 trace）。
     */
    ConsumeConcurrentlyStatus consume(List<MessageExt> messages) {
        for (MessageExt message : messages) {
            String eventId = message.getKeys();
            String traceParent = message.getUserProperty(TracePropagation.TRACEPARENT);
            try (TracePropagation.ConsumerSpan span =
                         tracePropagation.startConsumerSpan(traceParent, "message.process")) {
                span.tag("messaging.system", "rocketmq");
                span.tag("messaging.destination.name", properties.topic());
                span.tag("messaging.message.id", message.getMsgId());
                BusinessEvent event = json.readValue(message.getBody(), BusinessEvent.class);
                span.tag("event.type", event.eventType());
                span.tag("event.id", event.eventId());
                boolean handled = false;
                for (BusinessEventHandler handler : handlers) {
                    if (handler.supports(event.eventType())) {
                        handler.handle(event);
                        handled = true;
                    }
                }
                if (!handled) {
                    log.debug("没有处理器认领事件 {}（{}），跳过", event.eventId(), event.eventType());
                }
            } catch (Exception e) {
                // 整批重投：处理器必须幂等（通知消费者用 consumed_event 去重）
                log.error("消费事件失败，等待重新投递：msgId={} eventId={}", message.getMsgId(), eventId, e);
                return ConsumeConcurrentlyStatus.RECONSUME_LATER;
            }
        }
        return ConsumeConcurrentlyStatus.CONSUME_SUCCESS;
    }

    @Override
    public void stop() {
        try {
            consumer.shutdown();
        } finally {
            running = false;
        }
    }

    @Override
    public boolean isRunning() {
        return running;
    }
}
