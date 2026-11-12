package com.xinwei.kurumistock.messaging;

import com.xinwei.kurumistock.messaging.outbox.OutboxPublisher;
import com.xinwei.kurumistock.messaging.outbox.OutboxRepository;
import com.xinwei.kurumistock.support.IntegrationTest;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.BeforeEach;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import tools.jackson.databind.json.JsonMapper;

import java.math.BigDecimal;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * Outbox 发布器（ADR 0021）：用假的 EventTransport 直接 new 发布器，验证状态流转、失败退避、事件去重和清理，
 * 以及记录事件时抓到的 traceparent 原样交给传输层（消费端据此接续 trace）。
 */
class OutboxPublisherIT extends IntegrationTest {

    private static final String TOPIC = "business_event_v1";
    private static final Duration RETENTION = Duration.ofDays(7);
    private static final String TRACE_PARENT =
            "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";

    @Autowired OutboxRepository repository;
    @Autowired JsonMapper json;
    @Autowired JdbcTemplate jdbc;
    @Autowired PlatformTransactionManager transactionManager;

    @BeforeEach
    void isolatePublisherBatch() {
        // 默认配置现在会产出业务事件；本测试的整批条数断言只应看到自己的 fixture。
        // 基类事务会在测试后回滚这次删除，不影响其他 IT 的已提交数据。
        assertThat(org.springframework.transaction.support.TransactionSynchronizationManager.isActualTransactionActive())
                .as("整批 fixture 隔离必须在测试的回滚事务内，禁止改成 NOT_SUPPORTED 后清理共享数据")
                .isTrue();
        jdbc.update("DELETE FROM outbox_event");
    }

    /** 记录事件和收到的 traceparent、可配置失败的假传输层。 */
    private static final class RecordingTransport implements EventTransport {
        private final List<Sent> published = new ArrayList<>();
        private RuntimeException failure;
        private int attempts;

        @Override
        public void publish(BusinessEvent event, String traceParent) {
            attempts++;
            if (failure != null) {
                throw failure;
            }
            published.add(new Sent(event, traceParent));
        }
    }

    /** 一次投递：事件 + 传输层收到的 traceparent。 */
    private record Sent(BusinessEvent event, String traceParent) {
    }

    private OutboxPublisher publisher(EventTransport transport) {
        return new OutboxPublisher(repository, transport, json, transactionManager, 100, 8, RETENTION);
    }

    private void insert(BusinessEvent event) {
        insert(event, null);
    }

    private void insert(BusinessEvent event, String traceParent) {
        assertThat(repository.insert(event, TOPIC, json.writeValueAsString(event), traceParent)).isEqualTo(1);
    }

    private static BusinessEvent event(String eventId) {
        return new BusinessEvent(eventId, BusinessEvent.ORDER_FILLED, BusinessEvent.AGGREGATE_TYPE_ORDER, "1",
                Instant.parse("2026-01-01T00:00:00Z"), 1,
                Map.of("orderId", 1, "userId", 1, "symbol", "000001", "side", "buy", "orderType", "market",
                        "quantity", 10, "price", new BigDecimal("12.340")));
    }

    @Test
    void publishesPendingEventAndMarksPublished() {
        insert(event("order:1:filled"));
        RecordingTransport transport = new RecordingTransport();

        assertThat(publisher(transport).publishPending()).isEqualTo(1);

        assertThat(transport.published).extracting(sent -> sent.event().eventId()).containsExactly("order:1:filled");
        Map<String, Object> row = jdbc.queryForMap(
                "SELECT status, attempts, published_at FROM outbox_event WHERE event_id = ?", "order:1:filled");
        assertThat(row.get("status")).isEqualTo("published");
        assertThat(row.get("attempts")).isEqualTo(0);
        assertThat(row.get("published_at")).isNotNull();
        assertThat(publisher(transport).publishPending()).as("已发布的不再发送").isZero();
        assertThat(transport.attempts).isEqualTo(1);
    }

    @Test
    void failedPublishRecordsAttemptAndBacksOff() {
        insert(event("order:2:filled"));
        RecordingTransport transport = new RecordingTransport();
        transport.failure = new IllegalStateException("broker down");

        assertThat(publisher(transport).publishPending()).isZero();

        Map<String, Object> row = jdbc.queryForMap(
                "SELECT status, attempts, last_error, next_attempt_at > clock_timestamp() AS due "
                        + "FROM outbox_event WHERE event_id = ?", "order:2:filled");
        assertThat(row.get("status")).isEqualTo("pending");
        assertThat(row.get("attempts")).isEqualTo(1);
        assertThat((String) row.get("last_error")).contains("broker down");
        assertThat(row.get("due")).as("退避期间不该再被抢到").isEqualTo(true);

        Double backoff = jdbc.queryForObject(
                "SELECT extract(epoch FROM (next_attempt_at - clock_timestamp())) FROM outbox_event WHERE event_id = ?",
                Double.class, "order:2:filled");
        assertThat(backoff).as("第一次失败退避 2 秒").isBetween(0.0, 5.0);

        // 退避期内不会再取到这一行
        assertThat(publisher(transport).publishPending()).isZero();
        assertThat(transport.attempts).isEqualTo(1);

        // 到期后重试，失败次数累加，退避指数增长（2^attempts 秒）
        jdbc.update("UPDATE outbox_event SET next_attempt_at = now() - interval '1 second' WHERE event_id = ?",
                "order:2:filled");
        assertThat(publisher(transport).publishPending()).isZero();
        assertThat(jdbc.queryForObject("SELECT attempts FROM outbox_event WHERE event_id = ?", Integer.class,
                "order:2:filled")).isEqualTo(2);
        Double secondBackoff = jdbc.queryForObject(
                "SELECT extract(epoch FROM (next_attempt_at - clock_timestamp())) FROM outbox_event WHERE event_id = ?",
                Double.class, "order:2:filled");
        assertThat(secondBackoff).as("第二次失败退避 4 秒").isBetween(2.0, 7.0);
    }

    @Test
    void passesStoredTraceParentToTransport() {
        insert(event("order:6:filled"), TRACE_PARENT);
        RecordingTransport transport = new RecordingTransport();

        assertThat(publisher(transport).publishPending()).isEqualTo(1);

        assertThat(transport.published).singleElement().satisfies(sent -> {
            assertThat(sent.event().eventId()).isEqualTo("order:6:filled");
            assertThat(sent.traceParent()).isEqualTo(TRACE_PARENT);
        });
        assertThat(jdbc.queryForObject("SELECT trace_parent FROM outbox_event WHERE event_id = ?", String.class,
                "order:6:filled")).isEqualTo(TRACE_PARENT);
    }

    @Test
    void passesNullTraceParentForEventsWithoutTrace() {
        insert(event("order:7:filled"));
        RecordingTransport transport = new RecordingTransport();

        assertThat(publisher(transport).publishPending()).isEqualTo(1);

        assertThat(transport.published).singleElement().extracting(Sent::traceParent).isNull();
    }

    @Test
    void exhaustedEventsAreNotClaimedAgain() {
        insert(event("order:8:filled"));
        jdbc.update("UPDATE outbox_event SET attempts = 8 WHERE event_id = ?", "order:8:filled");
        jdbc.update("UPDATE outbox_event SET next_attempt_at = now() - interval '1 second' WHERE event_id = ?",
                "order:8:filled");
        RecordingTransport transport = new RecordingTransport();

        assertThat(publisher(transport).publishPending()).isZero();
        assertThat(transport.attempts).as("达到最大重试次数的事件不再被认领").isZero();
        Map<String, Object> row = jdbc.queryForMap(
                "SELECT attempts, status, next_attempt_at > clock_timestamp() AS future FROM outbox_event "
                        + "WHERE event_id = ?", "order:8:filled");
        assertThat(row.get("attempts")).isEqualTo(8);
        assertThat(row.get("status")).isEqualTo("pending");
        assertThat(repository.countExhausted(8)).isEqualTo(1);
    }

    @Test
    void duplicateEventIdIsStoredOnce() {
        insert(event("order:3:filled"));
        int duplicate = repository.insert(event("order:3:filled"), TOPIC,
                json.writeValueAsString(event("order:3:filled")), null);

        assertThat(duplicate).isZero();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM outbox_event WHERE event_id = ?", Integer.class,
                "order:3:filled")).isEqualTo(1);
    }

    @Test
    void purgeRemovesOnlyExpiredPublishedEvents() {
        insert(event("order:4:filled"));
        insert(event("order:5:filled"));
        RecordingTransport transport = new RecordingTransport();
        assertThat(publisher(transport).publishPending()).isEqualTo(2);
        jdbc.update("UPDATE outbox_event SET published_at = clock_timestamp() - interval '8 days' WHERE event_id = ?",
                "order:4:filled");
        jdbc.update("UPDATE outbox_event SET published_at = clock_timestamp() - interval '1 day' WHERE event_id = ?",
                "order:5:filled");

        assertThat(publisher(transport).purge()).as("只清理超过 7 天保留期的").isEqualTo(1);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM outbox_event WHERE event_id = ?", Integer.class,
                "order:4:filled")).isZero();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM outbox_event WHERE event_id = ?", Integer.class,
                "order:5:filled")).isEqualTo(1);
        assertThat(repository.pendingCount()).isZero();
    }
}
