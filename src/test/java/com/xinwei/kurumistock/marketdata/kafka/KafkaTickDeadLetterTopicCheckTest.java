package com.xinwei.kurumistock.marketdata.kafka;

import org.apache.kafka.clients.admin.Admin;
import org.apache.kafka.clients.admin.DescribeTopicsResult;
import org.apache.kafka.clients.admin.TopicDescription;
import org.apache.kafka.common.KafkaException;
import org.apache.kafka.common.KafkaFuture;
import org.apache.kafka.common.errors.TimeoutException;
import org.apache.kafka.common.errors.UnknownTopicOrPartitionException;
import org.apache.kafka.common.internals.KafkaFutureImpl;
import org.junit.jupiter.api.Test;

import java.time.Duration;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.anyCollection;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 启动时的死信 topic 检查（ADR 0023）：明确不存在 => 启动失败；连不上 / 超时 => 只告警继续启动。
 */
class KafkaTickDeadLetterTopicCheckTest {

    private static final String TOPIC = "market.tick.v1.dlq";

    @Test
    void existingTopicPasses() {
        Admin admin = adminAnswering(KafkaFuture.completedFuture(
                Map.of(TOPIC, new TopicDescription(TOPIC, false, List.of()))));

        assertThatCode(() -> check().check(admin)).doesNotThrowAnyException();
    }

    @Test
    void missingTopicFailsStartupWithTheCreateCommand() {
        Admin admin = adminAnswering(failed(new UnknownTopicOrPartitionException("no such topic")));

        assertThatThrownBy(() -> check().check(admin))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining(TOPIC)
                .hasMessageContaining("--create --topic " + TOPIC)
                .hasMessageContaining("dead-letter-enabled=false");
    }

    @Test
    void unreachableBrokerOnlyWarns() {
        Admin admin = adminAnswering(failed(new TimeoutException("timed out waiting for a node")));

        assertThatCode(() -> check().check(admin)).doesNotThrowAnyException();
    }

    @Test
    void neverAnsweringBrokerOnlyWarnsAfterTheTimeout() {
        Admin admin = adminAnswering(new KafkaFutureImpl<>());

        assertThatCode(() -> check().check(admin)).doesNotThrowAnyException();
    }

    @Test
    void adminThatCannotBeCreatedOnlyWarns() {
        KafkaTickDeadLetterTopicCheck check = new KafkaTickDeadLetterTopicCheck(() -> {
            throw new KafkaException("Failed to create new KafkaAdminClient");
        }, TOPIC, Duration.ofMillis(50));

        assertThatCode(check::afterSingletonsInstantiated).doesNotThrowAnyException();
    }

    @Test
    void describeTopicsThrowingSynchronouslyOnlyWarns() {
        Admin admin = mock(Admin.class);
        when(admin.describeTopics(anyCollection())).thenThrow(new KafkaException("client closed"));

        assertThatCode(() -> check().check(admin)).doesNotThrowAnyException();
    }

    @Test
    void adminIsClosedAfterTheCheck() {
        Admin admin = adminAnswering(KafkaFuture.completedFuture(Map.of()));

        new KafkaTickDeadLetterTopicCheck(() -> admin, TOPIC, Duration.ofMillis(50)).afterSingletonsInstantiated();

        verify(admin).close();
    }

    private static KafkaTickDeadLetterTopicCheck check() {
        return new KafkaTickDeadLetterTopicCheck(() -> {
            throw new AssertionError("单测直接调 check(admin)，不该建真的 Admin");
        }, TOPIC, Duration.ofMillis(50));
    }

    private static Admin adminAnswering(KafkaFuture<Map<String, TopicDescription>> answer) {
        Admin admin = mock(Admin.class);
        DescribeTopicsResult result = mock(DescribeTopicsResult.class);
        when(result.allTopicNames()).thenReturn(answer);
        when(admin.describeTopics(anyCollection())).thenReturn(result);
        return admin;
    }

    private static KafkaFuture<Map<String, TopicDescription>> failed(Throwable error) {
        KafkaFutureImpl<Map<String, TopicDescription>> future = new KafkaFutureImpl<>();
        future.completeExceptionally(error);
        return future;
    }
}
