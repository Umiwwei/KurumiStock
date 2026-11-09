package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.messaging.BusinessEvent;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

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
 */
@Service
public class NotificationService {

    private static final Logger log = LoggerFactory.getLogger(NotificationService.class);

    static final String TYPE_ORDER_FILLED = "ORDER_FILLED";
    static final String TYPE_ORDER_CANCELLED = "ORDER_CANCELLED";

    private final NotificationRepository repository;
    private final String consumerGroup;

    public NotificationService(NotificationRepository repository,
                               @Value("${app.messaging.rocketmq.consumer-group:kurumi-notification-consumer}")
                               String consumerGroup) {
        this.repository = repository;
        this.consumerGroup = consumerGroup;
    }

    /** 消费一条事件：已经消费过（或用户已收到同一事件的通知）就跳过。 */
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
        int inserted = repository.insertIfAbsent(userId, content.type(), content.title(), content.content(),
                event.eventId());
        if (inserted == 0) {
            log.debug("用户 {} 已经有事件 {} 的通知，跳过", userId, event.eventId());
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
