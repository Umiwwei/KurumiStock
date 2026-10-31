package com.xinwei.kurumistock.marketdata;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.time.Clock;
import java.time.LocalDate;
import java.time.ZoneOffset;

/**
 * market_tick 的分区维护：提前建好今天和明天（UTC）的分区，删除超过保留天数的分区。
 * 由 {@link MarketDataReplayRunner} 在写入期间定时调用。
 */
@Component
public class TickPartitionMaintenance {

    private final JdbcTemplate jdbc;
    private final Clock clock;

    @Autowired
    public TickPartitionMaintenance(JdbcTemplate jdbc) {
        this(jdbc, Clock.systemUTC());
    }

    TickPartitionMaintenance(JdbcTemplate jdbc, Clock clock) {
        this.jdbc = jdbc;
        this.clock = clock;
    }

    /**
     * @param retentionDays 除今天外保留几天；0 表示不删除
     * @return 删除的分区数
     */
    public int run(int retentionDays) {
        LocalDate today = LocalDate.now(clock.withZone(ZoneOffset.UTC));
        jdbc.queryForList("SELECT market_tick_ensure_partition(?::date)", today.toString());
        jdbc.queryForList("SELECT market_tick_ensure_partition(?::date)", today.plusDays(1).toString());
        if (retentionDays <= 0) {
            return 0;
        }
        Integer dropped = jdbc.queryForObject("SELECT market_tick_drop_partitions_before(?::date)",
                Integer.class, today.minusDays(retentionDays).toString());
        return dropped == null ? 0 : dropped;
    }
}
