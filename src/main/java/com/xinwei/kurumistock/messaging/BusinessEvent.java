package com.xinwei.kurumistock.messaging;

import java.time.Instant;
import java.util.Map;

/**
 * 一条业务事件（ADR 0021）。写完 outbox_event 后由发布器原样投递到 RocketMQ，消费者按 eventId 幂等。
 * <p>
 * eventId 是确定性的：业务对象 + 状态，例如 {@code order:42:placed}。同一个业务状态重复记录时主键冲突，
 * 不会产生两条事件；发送成功但标记已发布前崩溃，下一次重发同一个 eventId，由消费者的 consumed_event 挡住重复副作用。
 *
 * @param eventType     事件类型，同时作为 RocketMQ 的 tag（OrderPlaced / OrderFilled / OrderCancelled）
 * @param aggregateType 聚合类型，订单事件固定为 order
 * @param aggregateId   聚合 ID，订单事件是字符串形式的 orderId
 * @param occurredAt    业务发生时间（应用时钟）
 * @param schemaVersion 事件负载的版本，从 1 开始；不兼容的字段变更要升版本
 * @param payload       业务字段，见 {@link BusinessEventRecorder} 各方法
 */
public record BusinessEvent(String eventId,
                            String eventType,
                            String aggregateType,
                            String aggregateId,
                            Instant occurredAt,
                            int schemaVersion,
                            Map<String, Object> payload) {

    public static final String AGGREGATE_TYPE_ORDER = "order";

    public static final String ORDER_PLACED = "OrderPlaced";
    public static final String ORDER_FILLED = "OrderFilled";
    public static final String ORDER_CANCELLED = "OrderCancelled";

    /** 订单事件的确定性 eventId：{@code order:{orderId}:placed|filled|cancelled}。 */
    public static String orderEventId(int orderId, String action) {
        return "order:" + orderId + ":" + action;
    }
}
