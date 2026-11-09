package com.xinwei.kurumistock.stats;

import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.messaging.BusinessEventHandler;
import org.springframework.stereotype.Component;

/**
 * 个人交易统计的事件处理器（ADR 0021，workflow ②）：下单、成交、撤单都计入统计。
 * <p>
 * 它属于第二个消费组（{@code app.messaging.rocketmq.stats-consumer-group}），和通知组的
 * {@code NotificationEventHandler} 各自消费同一批事件、各自记自己的 consumed_event 账本。
 */
@Component
public class StatisticsEventHandler implements BusinessEventHandler {

    private final TradeStatService tradeStatService;

    public StatisticsEventHandler(TradeStatService tradeStatService) {
        this.tradeStatService = tradeStatService;
    }

    /**
     * 统计组的 handler，只会被统计组的消费者执行（ADR 0021）。组名取 {@link TradeStatService} 记账用的那个，
     * 只在一处读配置：handler 声明的组和写进 consumed_event 的组不能各读各的、读出两个值。
     */
    @Override
    public String consumerGroup() {
        return tradeStatService.consumerGroup();
    }

    @Override
    public boolean supports(String eventType) {
        return BusinessEvent.ORDER_PLACED.equals(eventType)
                || BusinessEvent.ORDER_FILLED.equals(eventType)
                || BusinessEvent.ORDER_CANCELLED.equals(eventType);
    }

    @Override
    public void handle(BusinessEvent event) {
        tradeStatService.handle(event);
    }
}
