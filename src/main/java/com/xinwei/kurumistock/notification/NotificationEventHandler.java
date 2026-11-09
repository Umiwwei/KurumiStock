package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.messaging.BusinessEventHandler;
import org.springframework.stereotype.Component;

/** 通知的事件处理器（ADR 0021）：成交、撤单产生站内通知，其他事件不关心。 */
@Component
public class NotificationEventHandler implements BusinessEventHandler {

    private final NotificationService notificationService;

    public NotificationEventHandler(NotificationService notificationService) {
        this.notificationService = notificationService;
    }

    /**
     * 通知组的 handler，只会被通知组的消费者执行（ADR 0021）。组名取 {@link NotificationService} 记账用的那个，
     * 只在一处读配置：handler 声明的组和写进 consumed_event 的组不能各读各的、读出两个值。
     */
    @Override
    public String consumerGroup() {
        return notificationService.consumerGroup();
    }

    @Override
    public boolean supports(String eventType) {
        return BusinessEvent.ORDER_FILLED.equals(eventType) || BusinessEvent.ORDER_CANCELLED.equals(eventType);
    }

    @Override
    public void handle(BusinessEvent event) {
        notificationService.handle(event);
    }
}
