package com.xinwei.kurumistock.messaging.rocketmq;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.messaging.EventTransport;
import org.apache.rocketmq.client.exception.MQClientException;
import org.apache.rocketmq.client.producer.DefaultMQProducer;
import org.apache.rocketmq.client.producer.SendResult;
import org.apache.rocketmq.common.message.Message;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.SmartLifecycle;
import tools.jackson.databind.json.JsonMapper;

import java.nio.charset.StandardCharsets;

/**
 * RocketMQ 版 {@link EventTransport}（ADR 0021）：同步发送，broker 确认后才返回。
 * <p>
 * 消息的 tag 是事件类型（消费者按 OrderFilled / OrderCancelled 过滤），key 是 eventId（便于按业务对象查消息）。
 * 发送失败抛异常，由 Outbox 发布器记录失败并退避重试，这里不做内部重试。
 * <p>
 * 生命周期：随 Spring 上下文启动/关闭 DefaultMQProducer；启动失败直接让上下文启动失败（配置了 RocketMQ 就应该连得上）。
 */
public class RocketMqEventTransport implements EventTransport, SmartLifecycle {

    private static final Logger log = LoggerFactory.getLogger(RocketMqEventTransport.class);
    private static final int SEND_TIMEOUT_MS = 5000;

    private final RocketMqProperties properties;
    private final JsonMapper json;
    private final DefaultMQProducer producer;
    private volatile boolean running;

    public RocketMqEventTransport(RocketMqProperties properties, JsonMapper json) {
        properties.validate();
        this.properties = properties;
        this.json = json;
        this.producer = new DefaultMQProducer(properties.producerGroup());
        this.producer.setNamesrvAddr(properties.nameServer());
        this.producer.setSendMsgTimeout(SEND_TIMEOUT_MS);
    }

    @Override
    public void publish(BusinessEvent event, String traceParent) throws Exception {
        if (!running) {
            throw new IllegalStateException("RocketMQ producer 未启动，事件 " + event.eventId() + " 暂时不能发送");
        }
        byte[] body = json.writeValueAsString(event).getBytes(StandardCharsets.UTF_8);
        Message message = new Message(properties.topic(), event.eventType(), event.eventId(), body);
        if (traceParent != null && !traceParent.isBlank()) {
            // 用户属性随消息体一起过 broker，消费端从 MessageExt.getUserProperty 取出来接续 trace
            message.putUserProperty(TracePropagation.TRACEPARENT, traceParent);
        }
        SendResult result = producer.send(message);
        log.debug("事件 {} 已投递：topic={} tag={} msgId={}", event.eventId(), properties.topic(),
                event.eventType(), result.getMsgId());
    }

    @Override
    public void start() {
        if (running) {
            return;
        }
        try {
            producer.start();
            running = true;
            log.info("RocketMQ 发布者已启动：namesrv={} topic={} producerGroup={}", properties.nameServer(),
                    properties.topic(), properties.producerGroup());
        } catch (MQClientException e) {
            throw new IllegalStateException("RocketMQ 发布者启动失败：namesrv=" + properties.nameServer()
                    + " producerGroup=" + properties.producerGroup(), e);
        }
    }

    @Override
    public void stop() {
        try {
            producer.shutdown();
        } finally {
            running = false;
        }
    }

    @Override
    public boolean isRunning() {
        return running;
    }
}
