package com.xinwei.kurumistock.marketdata;

import com.xinwei.kurumistock.support.IntegrationTest;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.io.BufferedWriter;
import java.io.IOException;
import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 回放 → 队列 → 写入线程 → 数据库的完整链路。写入线程用自己的事务，数据会真正提交，
 * 所以这个类不在测试事务里跑，结束后自己清理。时间用 2000 年，避免和其他数据混在一个分区。
 */
@Transactional(propagation = Propagation.NOT_SUPPORTED)
class TickIngestorIT extends IntegrationTest {

    static final Instant START = Instant.parse("2000-01-01T23:59:00Z");
    static final int TICKS = 20_000;
    static final String[] SYMBOLS = {"IT.A", "IT.B", "IT.C"};

    @Autowired TickWriter writer;
    @Autowired JdbcTemplate jdbc;

    @TempDir
    Path dir;

    @AfterEach
    void cleanUp() {
        jdbc.update("DELETE FROM latest_quote WHERE symbol LIKE 'IT.%'");
        jdbc.execute("DROP TABLE IF EXISTS market_tick_p20000101");
        jdbc.execute("DROP TABLE IF EXISTS market_tick_p20000102");
    }

    @Test
    void replaysFileIntoDatabaseOnceEvenWhenReplayedTwice() throws Exception {
        // 每 6ms 一笔，跨过 UTC 午夜
        Path file = dir.resolve("ticks.csv");
        try (BufferedWriter out = Files.newBufferedWriter(file)) {
            out.write(TickFileReader.HEADER + "\n");
            for (int i = 0; i < TICKS; i++) {
                out.write(START.plusMillis(6L * i) + "," + SYMBOLS[i % 3] + "," + i + "," + price(i) + ",1," + (i % 2 == 0 ? "B" : "S") + "\n");
            }
        }

        TickIngestor.Stats first = replay(file);
        assertThat(first.received()).isEqualTo(TICKS);
        assertThat(first.inserted()).isEqualTo(TICKS);
        assertThat(first.batches()).isGreaterThanOrEqualTo(TICKS / 1000);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM market_tick WHERE symbol LIKE 'IT.%'", Long.class)).isEqualTo(TICKS);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM market_tick_p20000102 WHERE symbol LIKE 'IT.%'", Long.class)).isPositive();

        int last = TICKS - 1;
        assertThat(jdbc.queryForObject("SELECT seq FROM latest_quote WHERE symbol = ?", Long.class, SYMBOLS[last % 3]))
                .isEqualTo(last);
        assertThat(jdbc.queryForObject("SELECT price FROM latest_quote WHERE symbol = ?", BigDecimal.class, SYMBOLS[last % 3]))
                .isEqualByComparingTo(price(last));

        TickIngestor.Stats again = replay(file);
        assertThat(again.received()).isEqualTo(TICKS);
        assertThat(again.inserted()).isZero();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM market_tick WHERE symbol LIKE 'IT.%'", Long.class)).isEqualTo(TICKS);
    }

    private static BigDecimal price(int i) {
        return BigDecimal.valueOf(10_000 + i, 2);
    }

    private TickIngestor.Stats replay(Path file) throws Exception {
        TickIngestor ingestor = new TickIngestor(writer, "replay", 1000, Duration.ofMillis(50), 2000).start();
        TickReplayer.systemDefault().replay(file, 0, false, ingestor, () -> false, new TickReplayer.Progress());
        ingestor.close(Duration.ofSeconds(30));
        TickIngestor.Stats stats = ingestor.stats();
        assertThat(stats.dropped()).isZero();
        assertThat(stats.failures()).isZero();
        return stats;
    }
}
