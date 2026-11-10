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
 * 业务事件消费者（ADR 0021）：推送模式、并发监听，只订阅本消费组需要的事件类型。
 * <p>
 * 每次启动一个实例就是一个 broker 消费组，组名、订阅表达式都由 {@link RocketMqConfiguration} 传进来；
 * 同一个 JVM 里可以有多个实例（通知组、统计组），它们各自持有独立的偏移和订阅，互不影响。
 * <p>
 * 只运行「组名和自己相同」的 {@link BusinessEventHandler}：每个 handler 都声明了自己的
 * {@link BusinessEventHandler#consumerGroup()}，别的组的 handler 不归这个消费者管。这样统计 handler
 * 不会被通知组的消费者顺带执行——它会在通知组名下写 consumed_event，等统计组真正消费时就被当成重复投递跳过了。
 * <p>
 * 每批消息逐条解析 {@link BusinessEvent}，{@code supports} 为 true 的处理。全部成功返回 CONSUME_SUCCESS；
 * 任何一条失败返回 RECONSUME_LATER，由 broker 重新投递（处理器必须幂等）。
 * <p>
 * 新消费组从最早的消息开始消费（CONSUME_FROM_FIRST_OFFSET），避免上线前已经发布的事件漏掉。
 */
public class BusinessEventConsumer implements SmartLifecycle {

    private static final Logger log = LoggerFactory.getLogger(BusinessEventConsumer.class);

    private final RocketMqProperties properties;
    private final String consumerGroup;
    private final String subscription;
    private final List<BusinessEventHandler> handlers;
    private final JsonMapper json;
    private final TracePropagation tracePropagation;
    private final DefaultMQPushConsumer consumer;
    private volatile boolean running;

    public BusinessEventConsumer(RocketMqProperties properties, String consumerGroup, String subscription,
                                 List<BusinessEventHandler> handlers, JsonMapper json,
                                 TracePropagation tracePropagation) {
        properties.validate();
        if (consumerGroup == null || consumerGroup.isBlank()) {
            throw new IllegalArgumentException("RocketMQ 消费者组名不能为空");
        }
        if (subscription == null || subscription.isBlank()) {
            throw new IllegalArgumentException("消费组 " + consumerGroup + " 的订阅表达式不能为空");
        }
        this.properties = properties;
        this.consumerGroup = consumerGroup;
        this.subscription = subscription;
        this.handlers = handlers.stream().filter(handler -> consumerGroup.equals(handler.consumerGroup())).toList();
        if (this.handlers.isEmpty()) {
            // 没有处理器的消费组照样会订阅、照样提交偏移：事件被静默吃掉，以后也重放不回来。
            // 不想要这个组就关掉它（consumer-enabled / stats-consumer-enabled），而不是让它空转
            throw new IllegalStateException("消费组 " + consumerGroup + " 没有登记任何处理器，启动它只会把事件"
                    + "静默确认掉。检查处理器的 consumerGroup() 是否和配置的组名一致，或者关掉这个消费组");
        }
        this.json = json;
        this.tracePropagation = tracePropagation;
        this.consumer = new DefaultMQPushConsumer(consumerGroup);
        this.consumer.setNamesrvAddr(properties.nameServer());
        this.consumer.setConsumeFromWhere(ConsumeFromWhere.CONSUME_FROM_FIRST_OFFSET);
    }

    @Override
    public void start() {
        if (running) {
            return;
        }
        try {
            consumer.subscribe(properties.topic(), subscription);
            consumer.registerMessageListener((MessageListenerConcurrently) (messages, context) -> consume(messages));
            consumer.start();
            running = true;
            log.info("RocketMQ 业务事件消费者已启动：namesrv={} topic={} tags={} consumerGroup={} handlers={}",
                    properties.nameServer(), properties.topic(), subscription, consumerGroup, handlers.size());
        } catch (MQClientException e) {
            throw new IllegalStateException("RocketMQ 消费者启动失败：namesrv=" + properties.nameServer()
                    + " consumerGroup=" + consumerGroup, e);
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
                span.tag("messaging.consumer.group", consumerGroup);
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
                    log.debug("消费组 {} 没有处理器认领事件 {}（{}），跳过", consumerGroup, event.eventId(), event.eventType());
                }
            } catch (Exception e) {
                // 整批重投：处理器必须幂等（通知消费者用 consumed_event 去重）
                log.error("消费事件失败，等待重新投递：consumerGroup={} msgId={} eventId={}", consumerGroup,
                        message.getMsgId(), eventId, e);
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
