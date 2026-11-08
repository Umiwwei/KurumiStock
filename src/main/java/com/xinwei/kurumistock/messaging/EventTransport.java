package com.xinwei.kurumistock.messaging;

/**
 * 业务事件的传输层（ADR 0021）。Outbox 发布器只依赖这个接口：成功返回，失败抛异常，由发布器记录失败并退避重试。
 * <p>
 * 生产实现是 RocketMQ（{@code com.xinwei.kurumistock.messaging.rocketmq.RocketMqEventTransport}）；
 * 测试可以直接实现一个只记录事件的假实现。
 */
public interface EventTransport {

    /** 把事件投递给 broker。broker 确认后才返回；失败抛异常。 */
    void publish(BusinessEvent event) throws Exception;
}
