package com.xinwei.kurumistock.marketdata;

import com.xinwei.kurumistock.support.IntegrationTest;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;

import java.math.BigDecimal;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class TickWriterIT extends IntegrationTest {

    static final Instant T0 = Instant.parse("2026-10-27T13:30:00Z");

    @Autowired TickWriter writer;
    @Autowired JdbcTemplate jdbc;

    @Test
    void writesTicksIntoDailyPartitionAndUpdatesLatestQuote() {
        TickWriter.Result result = writer.write(List.of(
                tick("TW.A", T0, 1, "10.01", null),
                tick("TW.A", T0.plusMillis(1), 2, "10.02", "B"),
                tick("TW.B", T0, 3, "0.00012345", "S")), "replay");

        assertThat(result).isEqualTo(new TickWriter.Result(3, 3));
        assertThat(jdbc.queryForObject("SELECT to_regclass('market_tick_p20261027') IS NOT NULL", Boolean.class)).isTrue();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM market_tick_p20261027 WHERE symbol LIKE 'TW.%'", Long.class)).isEqualTo(3);

        Map<String, Object> first = jdbc.queryForMap("SELECT side, source, price FROM market_tick WHERE symbol = 'TW.A' AND seq = 1");
        assertThat(first.get("side")).isNull();
        assertThat(first.get("source")).isEqualTo("replay");
        assertThat(latestPrice("TW.A")).isEqualByComparingTo("10.02");
        assertThat(latestPrice("TW.B")).isEqualByComparingTo("0.00012345");
    }

    @Test
    void rewritingTheSameBatchInsertsNothing() {
        List<Tick> batch = List.of(tick("TW.A", T0, 1, "10.01", "B"), tick("TW.A", T0, 2, "10.02", "B"));
        writer.write(batch, "replay");

        assertThat(writer.write(batch, "replay")).isEqualTo(new TickWriter.Result(2, 0));
        // 同一批里的重复也只写一次
        assertThat(writer.write(List.of(tick("TW.C", T0, 9, "1", "B"), tick("TW.C", T0, 9, "1", "B")), "replay").inserted())
                .isEqualTo(1);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM market_tick WHERE symbol LIKE 'TW.%'", Long.class)).isEqualTo(3);
    }

    @Test
    void latestQuoteMatchesTheStoredTickWhenABatchRepeatsAKeyWithDifferentPrices() {
        writer.write(List.of(tick("TW.D", T0, 1, "10", "B"), tick("TW.D", T0, 1, "99", "B")), "replay");

        BigDecimal stored = jdbc.queryForObject("SELECT price FROM market_tick WHERE symbol = 'TW.D'", BigDecimal.class);
        assertThat(latestPrice("TW.D")).isEqualByComparingTo(stored);
    }

    @Test
    void nanosecondTimestampsStillUpdateLatestQuote() {
        // 数据库只存到微秒；本批只有一笔、且带纳秒时，范围条件也不能把它漏掉
        writer.write(List.of(tick("TW.N", T0.plusNanos(123_456_789), 1, "42", "B")), "replay");

        assertThat(latestPrice("TW.N")).isEqualByComparingTo("42");
    }

    @Test
    void latestQuoteOnlyMovesForward() {
        writer.write(List.of(tick("TW.A", T0.plusSeconds(10), 5, "11", "B")), "replay");

        writer.write(List.of(tick("TW.A", T0, 1, "9", "B")), "replay");
        assertThat(latestPrice("TW.A")).isEqualByComparingTo("11");

        // 同一时刻按 seq 比较
        writer.write(List.of(tick("TW.A", T0.plusSeconds(10), 6, "12", "B")), "replay");
        assertThat(latestPrice("TW.A")).isEqualByComparingTo("12");
    }

    @Test
    void batchSpanningMidnightCreatesBothPartitions() {
        writer.write(List.of(
                tick("TW.A", Instant.parse("2026-10-28T23:59:59.999Z"), 1, "10", "B"),
                tick("TW.A", Instant.parse("2026-10-29T00:00:00Z"), 2, "10", "B")), "replay");

        assertThat(jdbc.queryForObject("SELECT count(*) FROM market_tick_p20261028 WHERE symbol = 'TW.A'", Long.class)).isEqualTo(1);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM market_tick_p20261029 WHERE symbol = 'TW.A'", Long.class)).isEqualTo(1);
    }

    @Test
    void maintenanceCreatesUpcomingPartitionsAndDropsExpiredOnes() {
        Clock clock = Clock.fixed(Instant.parse("2030-01-10T12:00:00Z"), ZoneOffset.UTC);
        TickPartitionMaintenance maintenance = new TickPartitionMaintenance(jdbc, clock);
        jdbc.queryForList("SELECT market_tick_ensure_partition('2030-01-07'::date)");
        jdbc.queryForList("SELECT market_tick_ensure_partition('2030-01-08'::date)");

        // 保留 2 天：留下 1 月 8 日及以后
        int dropped = maintenance.run(2);

        assertThat(dropped).isGreaterThanOrEqualTo(1);
        assertThat(exists("market_tick_p20300107")).isFalse();
        assertThat(exists("market_tick_p20300108")).isTrue();
        assertThat(exists("market_tick_p20300110")).isTrue();
        assertThat(exists("market_tick_p20300111")).isTrue();
        assertThat(maintenance.run(0)).isZero();
    }

    private boolean exists(String table) {
        return Boolean.TRUE.equals(jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, table));
    }

    private BigDecimal latestPrice(String symbol) {
        return jdbc.queryForObject("SELECT price FROM latest_quote WHERE symbol = ?", BigDecimal.class, symbol);
    }

    static Tick tick(String symbol, Instant ts, long seq, String price, String side) {
        return new Tick(symbol, ts, seq, new BigDecimal(price), new BigDecimal("100"), side);
    }
}
