package com.xinwei.kurumistock.messaging;

import com.xinwei.kurumistock.messaging.rocketmq.BusinessEventConsumer;
import com.xinwei.kurumistock.messaging.rocketmq.RocketMqEventTransport;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.ApplicationContext;

import static org.assertj.core.api.Assertions.assertThat;

/** 不覆盖任何消息配置：默认 Outbox + 进程内消费，不需要 broker。test profile 仅关闭后台调度。 */
class InProcessRoundTripIT extends EventDeliveryContract {
    @Autowired ApplicationContext context;

    @Test
    void defaultTransportNeedsNoRocketMqClients() {
        assertThat(context.getBean(EventTransport.class)).isInstanceOf(InProcessEventTransport.class);
        assertThat(context.getBeansOfType(RocketMqEventTransport.class)).isEmpty();
        assertThat(context.getBeansOfType(BusinessEventConsumer.class)).isEmpty();
    }
}
