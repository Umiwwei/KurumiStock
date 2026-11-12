package com.xinwei.kurumistock.messaging;

import com.xinwei.kurumistock.config.TracePropagationTestSupport;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.slf4j.MDC;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.*;

class InProcessEventTransportTest {
    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void failedConsumerDoesNotPreventTheOtherGroupFromRunning(boolean supportsFails) throws Exception {
        BusinessEvent event = new BusinessEvent("order:1:filled", BusinessEvent.ORDER_FILLED, "order", "1",
                Instant.now(), 1, Map.of());
        BusinessEventHandler notification = handler("notification");
        BusinessEventHandler stats = handler("stats");
        if (supportsFails) {
            when(notification.supports(event.eventType())).thenThrow(new IllegalStateException("通知失败"));
        } else {
            doThrow(new IllegalStateException("通知失败")).when(notification).handle(event);
        }
        var transport = transport(List.of(notification, stats));
        try {
            assertThatThrownBy(() -> transport.publish(event,
                    "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"))
                    .hasMessage("通知失败");
            verify(stats).handle(event);
            assertThat(MDC.get("trace_id")).isNull();
        } finally {
            MDC.clear();
        }
    }

    @Test
    void missingOrUnknownConsumerGroupsFailBeforeDispatch() {
        assertThatThrownBy(() -> transport(List.of(handler("notification"))))
                .hasMessageContaining("stats");
        assertThatThrownBy(() -> transport(List.of(handler("typo"), handler("stats"))))
                .hasMessageContaining("typo");
    }

    @Test
    void rocketMqExplicitlyExcludesTheLocalTransport() {
        new ApplicationContextRunner().withUserConfiguration(InProcessEventConfiguration.class)
                .withPropertyValues("app.messaging.rocketmq.enabled=true")
                .run(context -> assertThat(context).doesNotHaveBean(EventTransport.class));
    }

    @Test
    void disablingEventsLeavesNoPublisherAndUsesNoopRecorder() {
        new ApplicationContextRunner()
                .withUserConfiguration(InProcessEventConfiguration.class, BusinessEventConfiguration.class)
                .withPropertyValues("app.messaging.events.enabled=false")
                .run(context -> {
                    assertThat(context).doesNotHaveBean(EventTransport.class);
                    assertThat(context).hasSingleBean(NoopBusinessEventRecorder.class);
                });
    }

    private static BusinessEventHandler handler(String group) {
        BusinessEventHandler handler = mock(BusinessEventHandler.class);
        when(handler.consumerGroup()).thenReturn(group);
        when(handler.supports(anyString())).thenReturn(true);
        return handler;
    }

    private static InProcessEventTransport transport(List<BusinessEventHandler> handlers) {
        return new InProcessEventTransport(handlers, Set.of("notification", "stats"),
                TracePropagationTestSupport.newTracePropagation());
    }
}
