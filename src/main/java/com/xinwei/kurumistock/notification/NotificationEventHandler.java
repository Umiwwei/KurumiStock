package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.messaging.BusinessEventHandler;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** 通知的事件处理器（ADR 0021）：成交、撤单产生站内通知，其他事件不关心。 */
@Component
public class NotificationEventHandler implements BusinessEventHandler {

    private final NotificationService notificationService;
    private final String consumerGroup;

    public NotificationEventHandler(NotificationService notificationService,
                                    @Value("${app.messaging.rocketmq.consumer-group:kurumi-notification-consumer}") String consumerGroup) {
        this.notificationService = notificationService;
        this.consumerGroup = consumerGroup;
    }

    /** 通知组的 handler，只会被通知组的消费者执行（ADR 0021）。 */
    @Override
    public String consumerGroup() {
        return consumerGroup;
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
