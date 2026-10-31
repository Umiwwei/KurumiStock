package com.xinwei.kurumistock.marketdata;

import com.xinwei.kurumistock.support.IntegrationTest;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;

import java.io.IOException;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Random;

import static org.assertj.core.api.Assertions.assertThat;

/** TickWriter 写入时增量维护的 1 分钟线和日线（ADR 0010）。 */
class BarAggregationIT extends IntegrationTest {

    static final Instant T0 = Instant.parse("2026-10-27T13:30:00Z");

    @Autowired TickWriter writer;
    @Autowired JdbcTemplate jdbc;

    @Test
    void aggregatesOhlcvPerMinuteAndPerDay() {
        writer.write(List.of(
                tick("BAR.A", T0.plusSeconds(1), 1, "10", "2"),
                tick("BAR.A", T0.plusSeconds(20), 2, "12", "1"),
                tick("BAR.A", T0.plusSeconds(30), 3, "9", "3"),
                tick("BAR.A", T0.plusSeconds(59), 4, "11", "4"),
                tick("BAR.A", T0.plusSeconds(61), 5, "13", "1")), "replay");

        Map<String, Object> first = bar1m("BAR.A", T0);
        assertBar(first, "10", "12", "9", "11", "10", 4);
        // 10×2 + 12×1 + 9×3 + 11×4
        assertThat((BigDecimal) first.get("turnover")).isEqualByComparingTo("103");
        assertBar(bar1m("BAR.A", T0.plusSeconds(60)), "13", "13", "13", "13", "1", 1);
        assertBar(bar1d("BAR.A", "2026-10-27"), "10", "13", "9", "13", "11", 5);
    }

    @Test
    void duplicatesAreNotCountedTwice() {
        List<Tick> batch = List.of(tick("BAR.B", T0, 1, "10", "1"), tick("BAR.B", T0, 2, "11", "1"));
        writer.write(batch, "replay");
        writer.write(batch, "replay");
        // 同一批里的重复
        writer.write(List.of(tick("BAR.B", T0, 3, "12", "1"), tick("BAR.B", T0, 3, "12", "1")), "replay");

        assertBar(bar1m("BAR.B", T0), "10", "12", "10", "12", "3", 3);
        assertBar(bar1d("BAR.B", "2026-10-27"), "10", "12", "10", "12", "3", 3);
    }

    @Test
    void lateTicksReplaceOpenAndOnlyNewerTicksReplaceClose() {
        writer.write(List.of(tick("BAR.C", T0.plusSeconds(10), 5, "10", "1")), "replay");
        // 更早的成交晚到：只改开盘
        writer.write(List.of(tick("BAR.C", T0.plusSeconds(5), 9, "8", "1")), "replay");
        assertBar(bar1m("BAR.C", T0), "8", "10", "8", "10", "2", 2);

        // 同一时刻按 seq 比较：seq 更小的是更早的成交
        writer.write(List.of(tick("BAR.C", T0.plusSeconds(5), 1, "7", "1")), "replay");
        writer.write(List.of(tick("BAR.C", T0.plusSeconds(10), 6, "11", "1")), "replay");
        Map<String, Object> bar = bar1m("BAR.C", T0);
        assertBar(bar, "7", "11", "7", "11", "4", 4);
        assertThat(bar.get("open_seq")).isEqualTo(1L);
        assertThat(bar.get("close_seq")).isEqualTo(6L);
    }

    @Test
    void dayBoundaryIsUtcMidnight() {
        writer.write(List.of(
                tick("BAR.D", Instant.parse("2026-10-28T23:59:59.999Z"), 1, "10", "1"),
                tick("BAR.D", Instant.parse("2026-10-29T00:00:00Z"), 2, "20", "1")), "replay");

        assertBar(bar1d("BAR.D", "2026-10-28"), "10", "10", "10", "10", "1", 1);
        assertBar(bar1d("BAR.D", "2026-10-29"), "20", "20", "20", "20", "1", 1);
        assertThat(bar1m("BAR.D", Instant.parse("2026-10-28T23:59:00Z")).get("trade_count")).isEqualTo(1L);
    }

    @Test
    void incrementalBarsMatchAFullRecomputationFromTicks() {
        // 随机价格、乱序分批、批内和批间重复：增量结果必须和直接从 market_tick 重算的完全一样
        writeRandomTicksInShuffledBatches();

        assertThat(jdbc.queryForObject("SELECT count(*) FROM market_bar_1d WHERE symbol LIKE 'BAR.R%'", Long.class))
                .isGreaterThanOrEqualTo(8); // 4 只 × 2 天，确认数据确实跨了天
        assertThat(differences("market_bar_1m", "bucket", "date_trunc('minute', ts, 'UTC')")).isZero();
        assertThat(differences("market_bar_1d", "trade_date", "(ts AT TIME ZONE 'UTC')::date")).isZero();
        assertThat(jdbc.queryForObject("SELECT sum(trade_count) FROM market_bar_1m WHERE symbol LIKE 'BAR.R%'", Long.class))
                .isEqualTo(jdbc.queryForObject("SELECT count(*) FROM market_tick WHERE symbol LIKE 'BAR.R%'", Long.class));
    }

    @Test
    void migrationBackfillMatchesTheIncrementalBars() throws IOException {
        // V3 迁移里回补已有成交的 SQL（日线从 1 分钟线汇总）必须和增量写入的口径一致
        writeRandomTicksInShuffledBatches();
        List<Map<String, Object>> incremental1m = jdbc.queryForList(BARS_1M);
        List<Map<String, Object>> incremental1d = jdbc.queryForList(BARS_1D);

        jdbc.update("DELETE FROM market_bar_1m");
        jdbc.update("DELETE FROM market_bar_1d");
        for (String statement : backfillStatements()) {
            jdbc.update(statement);
        }

        assertThat(jdbc.queryForList(BARS_1M)).isNotEmpty().isEqualTo(incremental1m);
        assertThat(jdbc.queryForList(BARS_1D)).isNotEmpty().isEqualTo(incremental1d);
    }

    private static final String BAR_COLUMNS = """
            open, high, low, close, volume, turnover, trade_count, open_ts, open_seq, close_ts, close_seq""";
    private static final String BARS_1M = "SELECT symbol, bucket, " + BAR_COLUMNS
            + " FROM market_bar_1m WHERE symbol LIKE 'BAR.R%' ORDER BY symbol, bucket";
    private static final String BARS_1D = "SELECT symbol, trade_date, " + BAR_COLUMNS
            + " FROM market_bar_1d WHERE symbol LIKE 'BAR.R%' ORDER BY symbol, trade_date";

    /** V3__market_bar.sql 里「回补已有的成交」之后的语句。 */
    private static List<String> backfillStatements() throws IOException {
        String sql = new ClassPathResource("db/migration/V3__market_bar.sql").getContentAsString(StandardCharsets.UTF_8);
        int start = sql.indexOf("回补已有的成交");
        assertThat(start).isPositive();
        return Arrays.stream(sql.substring(sql.indexOf('\n', start)).split(";"))
                .map(String::strip)
                .filter(statement -> statement.lines().anyMatch(line -> !line.isBlank() && !line.startsWith("--")))
                .toList();
    }

    private void writeRandomTicksInShuffledBatches() {
        Random random = new Random(42);
        List<Tick> ticks = new ArrayList<>();
        for (int i = 0; i < 3000; i++) {
            String symbol = "BAR.R" + random.nextInt(4);
            // 20 个整点附近各 3 分钟，从 13:30 到第二天 08:30，跨 UTC 零点
            Instant ts = T0.plusMillis(random.nextInt(20) * 3_600_000L + random.nextInt(180_000));
            ticks.add(tick(symbol, ts, random.nextInt(50), BigDecimal.valueOf(100 + random.nextInt(10_000), 2).toPlainString(),
                    String.valueOf(1 + random.nextInt(5))));
        }
        Collections.shuffle(ticks, random);
        for (int from = 0; from < ticks.size(); ) {
            int to = Math.min(ticks.size(), from + 1 + random.nextInt(400));
            List<Tick> batch = new ArrayList<>(ticks.subList(from, to));
            batch.addAll(ticks.subList(Math.max(0, from - 20), from)); // 带上一些已经写过的
            writer.write(batch, "replay");
            from = to;
        }
    }

    /** 增量维护的 K 线和从 market_tick 全量重算的结果对比，返回不一致的行数（两个方向都算）。 */
    private long differences(String table, String keyColumn, String keyExpression) {
        String recomputed = """
                SELECT symbol, %2$s AS k,
                       (array_agg(price ORDER BY ts, seq))[1] AS open, max(price) AS high, min(price) AS low,
                       (array_agg(price ORDER BY ts DESC, seq DESC))[1] AS close,
                       sum(size) AS volume, sum(price * size) AS turnover, count(*) AS trade_count
                FROM market_tick WHERE symbol LIKE 'BAR.R%%'
                GROUP BY symbol, %2$s""".formatted(table, keyExpression);
        String stored = """
                SELECT symbol, %2$s AS k, open, high, low, close, volume, turnover, trade_count
                FROM %1$s WHERE symbol LIKE 'BAR.R%%'""".formatted(table, keyColumn);
        return jdbc.queryForObject("SELECT count(*) FROM ((" + recomputed + " EXCEPT " + stored + ") UNION ALL ("
                + stored + " EXCEPT " + recomputed + ")) d", Long.class);
    }

    private Map<String, Object> bar1m(String symbol, Instant bucket) {
        return jdbc.queryForMap("SELECT * FROM market_bar_1m WHERE symbol = ? AND bucket = ?::timestamptz",
                symbol, bucket.toString());
    }

    private Map<String, Object> bar1d(String symbol, String date) {
        return jdbc.queryForMap("SELECT * FROM market_bar_1d WHERE symbol = ? AND trade_date = ?::date", symbol, date);
    }

    private static void assertBar(Map<String, Object> bar, String open, String high, String low, String close,
                                  String volume, long count) {
        assertThat((BigDecimal) bar.get("open")).as("open").isEqualByComparingTo(open);
        assertThat((BigDecimal) bar.get("high")).as("high").isEqualByComparingTo(high);
        assertThat((BigDecimal) bar.get("low")).as("low").isEqualByComparingTo(low);
        assertThat((BigDecimal) bar.get("close")).as("close").isEqualByComparingTo(close);
        assertThat((BigDecimal) bar.get("volume")).as("volume").isEqualByComparingTo(volume);
        assertThat(bar.get("trade_count")).as("trade_count").isEqualTo(count);
    }

    private static Tick tick(String symbol, Instant ts, long seq, String price, String size) {
        return new Tick(symbol, ts, seq, new BigDecimal(price), new BigDecimal(size), null);
    }
}
