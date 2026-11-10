package com.xinwei.kurumistock.messaging;

/**
 * 业务事件消费者（ADR 0021）。RocketMQ 的推送消费者收到事件后遍历「本消费组」的实现，{@code supports} 为 true 的处理。
 * <p>
 * 同一个事件可能被投递多次（至少一次语义），实现必须幂等：例如通知消费者用 consumed_event 去重。
 * <p>
 * 消费组必须显式声明（{@link #consumerGroup()} 没有默认实现，编译期强制表态）：一个 handler 只应由它所属组的
 * 消费者执行。否则统计 handler 会被通知组的消费者顺带跑一遍，用通知组的名字写进 consumed_event 账本，
 * 等统计组真正消费时就会被误判为「已处理」——去重账本是按 (consumer_group, event_id) 分的。
 */
public interface BusinessEventHandler {

    /**
     * 这个处理器所属的消费组，取值必须等于某个已装配消费者的组名
     * （{@code app.messaging.rocketmq.consumer-group} 或 {@code app.messaging.rocketmq.stats-consumer-group}）。
     * 消费者只运行组名和自己相同的 handler；组名对不上会在启动时失败。
     */
    String consumerGroup();

    /** 是否处理这个事件类型（OrderPlaced / OrderFilled / OrderCancelled）。 */
    boolean supports(String eventType);

    /** 处理事件。抛异常时消息会被重新投递。 */
    void handle(BusinessEvent event);
}
