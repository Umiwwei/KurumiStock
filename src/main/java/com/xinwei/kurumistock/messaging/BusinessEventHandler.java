package com.xinwei.kurumistock.messaging;

/**
 * 业务事件消费者（ADR 0021）。RocketMQ 的推送消费者收到事件后遍历所有实现，{@code supports} 为 true 的处理。
 * <p>
 * 同一个事件可能被投递多次（至少一次语义），实现必须幂等：例如通知消费者用 consumed_event 去重。
 */
public interface BusinessEventHandler {

    /** 是否处理这个事件类型（OrderPlaced / OrderFilled / OrderCancelled）。 */
    boolean supports(String eventType);

    /** 处理事件。抛异常时消息会被重新投递。 */
    void handle(BusinessEvent event);
}
