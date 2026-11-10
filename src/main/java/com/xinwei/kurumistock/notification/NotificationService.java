package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.jooq.tables.records.UserNotificationRecord;
import com.xinwei.kurumistock.messaging.BusinessEvent;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.List;
import java.util.Map;

/**
 * 站内通知（ADR 0021）：把业务事件变成 user_notification 里的一行。
 * <p>
 * 幂等两层：先往 consumed_event 插一条 (consumer_group, event_id)，插入冲突（返回 0）说明这个消费组已经处理过，
 * 直接返回；通知表本身还有 (user_id, event_id) 唯一键兜底。两者和业务写入在同一个事务里。
 * <p>
 * 只处理通知有关的事件：OrderFilled（成交提醒）、OrderCancelled（撤单提醒）。
 * <p>
 * 通知真正落库（事务提交）之后才通过 {@link NotificationStreamService} 实时推给在线的前端（ADR 0023）：
 * 事务回滚不会有推送；重复投递因为唯一键冲突拿不到新行，也不会推第二次。
 */
@Service
public class NotificationService {

    private static final Logger log = LoggerFactory.getLogger(NotificationService.class);

    static final String TYPE_ORDER_FILLED = "ORDER_FILLED";
    static final String TYPE_ORDER_CANCELLED = "ORDER_CANCELLED";

    private final NotificationRepository repository;
    private final NotificationStreamService stream;
    private final String consumerGroup;

    public NotificationService(NotificationRepository repository,
                               NotificationStreamService stream,
                               @Value("${app.messaging.rocketmq.consumer-group:kurumi-notification-consumer}")
                               String consumerGroup) {
        this.repository = repository;
        this.stream = stream;
        this.consumerGroup = consumerGroup;
    }

    /** 消费一条事件：已经消费过（或用户已收到同一事件的通知）就跳过。 */
    /** 这个服务记 consumed_event 用的消费组名；对应 handler 的 {@code consumerGroup()} 也取这个值。 */
    public String consumerGroup() {
        return consumerGroup;
    }

    @Transactional
    public void handle(BusinessEvent event) {
        if (event == null || event.eventId() == null || event.eventType() == null) {
            log.warn("收到不完整的事件，忽略：{}", event);
            return;
        }
        // 先在内存里校验并算出文案，再写 consumed_event：否则遇到暂时没有文案/缺少 userId 的事件，
        // 会被永久标记为「已消费」，以后补文案或修数据也无法重放。
        NotificationContent content = describe(event);
        if (content == null) {
            log.debug("事件 {} 的类型 {} 不产生通知，跳过", event.eventId(), event.eventType());
            return;
        }
        Integer userId = integer(event.payload() == null ? null : event.payload().get("userId"));
        if (userId == null) {
            log.warn("事件 {} 缺少 userId，暂时无法发送通知，不记 consumed_event", event.eventId());
            return;
        }
        if (repository.insertConsumed(consumerGroup, event.eventId()) == 0) {
            log.debug("事件 {} 已由消费组 {} 消费过，跳过", event.eventId(), consumerGroup);
            return;
        }
        UserNotificationRecord created = repository.insertIfAbsent(userId, content.type(), content.title(),
                content.content(), event.eventId());
        if (created == null) {
            log.debug("用户 {} 已经有事件 {} 的通知，跳过（也不重复推送）", userId, event.eventId());
            return;
        }
        publishAfterCommit(userId, event.eventId(), NotificationDto.of(created));
    }

    /**
     * 通知已经写进本事务，但还没提交：等提交成功（afterCommit）再推给 SSE 连接。
     * <p>
     * 推送的载荷就是刚插进去的那一行（notification_id、create_time 都是数据库给的），
     * 前端拿到推送直接渲染，也不会和轮询接口的结果打架。没有活动事务（比如手工调用）时直接推。
     * <p>
     * 推送失败绝不能抛出：afterCommit 里的异常会从 commit() 冒到 MQ 消费端，消息会被当成消费失败重投。
     */
    private void publishAfterCommit(int userId, String eventId, NotificationDto notification) {
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    push(userId, eventId, notification);
                }
            });
            return;
        }
        push(userId, eventId, notification);
    }

    private void push(int userId, String eventId, NotificationDto notification) {
        try {
            stream.publish(userId, eventId, notification);
        } catch (RuntimeException e) {
            log.warn("事件 {} 的实时推送失败（不影响通知落库和消费）：{}", eventId, e.toString());
        }
    }

    /**
     * @param before     游标：上一页最后一条的 notificationId，null 表示第一页
     * @param unreadOnly 只看未读
     */
    public List<NotificationDto> list(int userId, int limit, Long before, boolean unreadOnly) {
        return repository.findByUser(userId, limit, before, unreadOnly).stream().map(NotificationDto::of).toList();
    }

    public long unreadCount(int userId) {
        return repository.unreadCount(userId);
    }

    /** @return false 表示通知不存在或不属于这个用户，调用方返回 404 */
    public boolean markRead(long notificationId, int userId) {
        return repository.markRead(notificationId, userId) > 0;
    }

    /** 把本人所有未读通知标记为已读，返回本次标记条数。 */
    public int markAllRead(int userId) {
        return repository.markAllRead(userId);
    }

    private record NotificationContent(String type, String title, String content) {
    }

    /** 按事件类型生成中文文案；不是通知关心的事件返回 null。 */
    private static NotificationContent describe(BusinessEvent event) {
        Map<String, Object> payload = event.payload();
        if (payload == null) {
            return null;
        }
        String symbol = text(payload.get("symbol"));
        String side = sideText(text(payload.get("side")));
        String quantity = quantityText(payload.get("quantity"));
        if (BusinessEvent.ORDER_FILLED.equals(event.eventType())) {
            String price = priceText(payload.get("price"));
            String line = "成交提醒：%s %s %s 股 @ %s".formatted(side, symbol, quantity, price);
            return new NotificationContent(TYPE_ORDER_FILLED, "成交提醒", line);
        }
        if (BusinessEvent.ORDER_CANCELLED.equals(event.eventType())) {
            String limitPrice = priceText(payload.get("limitPrice"));
            String line = "撤单提醒：%s %s %s 股（限价 %s）已撤销".formatted(side, symbol, quantity, limitPrice);
            return new NotificationContent(TYPE_ORDER_CANCELLED, "撤单提醒", line);
        }
        return null;
    }

    private static String sideText(String side) {
        if ("buy".equalsIgnoreCase(side)) {
            return "买入";
        }
        if ("sell".equalsIgnoreCase(side)) {
            return "卖出";
        }
        return "交易";
    }

    /** 数量按去掉多余 0 的形式展示（10.00 → 10）。 */
    private static String quantityText(Object value) {
        BigDecimal quantity = decimal(value);
        return quantity == null ? "?" : quantity.stripTrailingZeros().toPlainString();
    }

    /** 价格和业务表精度一致，固定 3 位小数（12.34 → 12.340）。 */
    private static String priceText(Object value) {
        BigDecimal price = decimal(value);
        return price == null ? "?" : price.setScale(3, RoundingMode.HALF_UP).toPlainString();
    }

    private static String text(Object value) {
        return value == null ? "?" : value.toString();
    }

    private static BigDecimal decimal(Object value) {
        if (value instanceof BigDecimal bigDecimal) {
            return bigDecimal;
        }
        if (value instanceof Number number) {
            return new BigDecimal(number.toString());
        }
        if (value instanceof String string && !string.isBlank()) {
            return new BigDecimal(string);
        }
        return null;
    }

    private static Integer integer(Object value) {
        if (value instanceof Number number) {
            return number.intValue();
        }
        if (value instanceof String string && !string.isBlank()) {
            return Integer.valueOf(string.trim());
        }
        return null;
    }
}
