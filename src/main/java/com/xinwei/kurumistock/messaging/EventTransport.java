package com.xinwei.kurumistock.messaging;

/**
 * 业务事件的传输层（ADR 0021）。Outbox 发布器只依赖这个接口：成功返回，失败抛异常，由发布器记录失败并退避重试。
 * <p>
 * 默认实现是进程内分发，显式启用时使用 RocketMQ（{@code com.xinwei.kurumistock.messaging.rocketmq.RocketMqEventTransport}）；
 * 测试可以直接实现一个只记录事件的假实现。
 */
public interface EventTransport {

    /**
     * 投递事件。进程内处理器提交或 broker 确认后返回；失败抛异常。
     *
     * @param traceParent 记录事件时的 W3C traceparent，可为空；生产实现把它放进消息属性，让消费端接上同一个 trace
     */
    void publish(BusinessEvent event, String traceParent) throws Exception;
}
