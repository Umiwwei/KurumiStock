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

    @Override
    public boolean supports(String eventType) {
        return BusinessEvent.ORDER_FILLED.equals(eventType) || BusinessEvent.ORDER_CANCELLED.equals(eventType);
    }

    @Override
    public void handle(BusinessEvent event) {
        notificationService.handle(event);
    }
}
