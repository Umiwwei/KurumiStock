package com.xinwei.kurumistock.messaging;

import com.xinwei.kurumistock.messaging.rocketmq.ConsumedEventPurger;
import com.xinwei.kurumistock.support.IntegrationTest;
import org.jooq.DSLContext;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;

import java.time.Duration;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * consumed_event 的保留期清理（ADR 0021/0023）：只删保留期之外的去重记录，不管属于哪个消费组；
 * 保留期内的记录一条都不能动，否则重投的同一事件会被当成新事件。
 */
class ConsumedEventPurgerIT extends IntegrationTest {

    @Autowired DSLContext dsl;
    @Autowired JdbcTemplate jdbc;

    @Test
    void onlyRecordsOlderThanTheRetentionArePurged() {
        String notificationGroup = "purge-it-notification-" + UUID.randomUUID();
        String statsGroup = "purge-it-stats-" + UUID.randomUUID();
        insert(notificationGroup, "order:1:filled", "8 days");
        insert(statsGroup, "order:1:filled", "8 days");
        insert(notificationGroup, "order:2:filled", "6 days");
        insert(statsGroup, "order:3:placed", "1 minute");

        int purged = new ConsumedEventPurger(dsl, Duration.ofDays(7)).purge();

        assertThat(purged).as("两个组各一条过期的").isGreaterThanOrEqualTo(2);
        assertThat(remaining(notificationGroup)).containsExactly("order:2:filled");
        assertThat(remaining(statsGroup)).containsExactly("order:3:placed");
    }

    private void insert(String group, String eventId, String age) {
        jdbc.update("INSERT INTO consumed_event (consumer_group, event_id, consumed_at) "
                + "VALUES (?, ?, clock_timestamp() - ?::interval)", group, eventId, age);
    }

    private java.util.List<String> remaining(String group) {
        return jdbc.queryForList("SELECT event_id FROM consumed_event WHERE consumer_group = ? ORDER BY event_id",
                String.class, group);
    }
}
