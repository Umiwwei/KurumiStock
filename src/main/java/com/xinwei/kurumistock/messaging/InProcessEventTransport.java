package com.xinwei.kurumistock.messaging;

import com.xinwei.kurumistock.config.TracePropagation;

import java.util.List;
import java.util.Set;

/**
 * 无 broker 的 Outbox 分发：复用原处理器及其事务、消费组和 consumed_event 账本。
 * 两组都成功返回才允许发布器标记 published；一组失败仍尝试另一组，重试时已成功的组自行去重。
 */
public class InProcessEventTransport implements EventTransport {

    private final List<BusinessEventHandler> handlers;
    private final TracePropagation tracePropagation;

    public InProcessEventTransport(List<BusinessEventHandler> handlers, Set<String> groups,
                                   TracePropagation tracePropagation) {
        for (BusinessEventHandler handler : handlers) {
            if (handler.consumerGroup() == null || !groups.contains(handler.consumerGroup())) {
                throw new IllegalStateException("进程内事件处理器的消费组未配置：" + handler.consumerGroup());
            }
        }
        for (String group : groups) {
            if (handlers.stream().noneMatch(handler -> group.equals(handler.consumerGroup()))) {
                throw new IllegalStateException("进程内消费组没有处理器：" + group);
            }
        }
        this.handlers = List.copyOf(handlers);
        this.tracePropagation = tracePropagation;
    }

    @Override
    public void publish(BusinessEvent event, String traceParent) throws Exception {
        Exception failure = null;
        for (BusinessEventHandler handler : handlers) {
            try {
                if (!handler.supports(event.eventType())) {
                    continue;
                }
                try (var span = tracePropagation.startConsumerSpan(traceParent, "message.process")) {
                    span.tag("messaging.system", "inprocess");
                    span.tag("messaging.consumer.group", handler.consumerGroup());
                    span.tag("event.type", event.eventType());
                    span.tag("event.id", event.eventId());
                    handler.handle(event);
                }
            } catch (Exception e) {
                if (failure == null) {
                    failure = e;
                } else if (failure != e) {
                    failure.addSuppressed(e);
                }
            }
        }
        if (failure != null) {
            throw failure;
        }
    }
}
