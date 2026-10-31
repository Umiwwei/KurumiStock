package com.xinwei.kurumistock.marketdata;

import org.postgresql.PGConnection;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceUtils;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import javax.sql.DataSource;
import java.io.IOException;
import java.io.StringReader;
import java.io.UncheckedIOException;
import java.sql.Connection;
import java.sql.SQLException;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.List;
import java.util.TreeSet;

/**
 * 批量写入逐笔成交，并在同一事务里更新 latest_quote、1 分钟线和日线（ADR 0010）。
 * <p>
 * 先 COPY 进会话级临时表，再 {@code INSERT … ON CONFLICT DO NOTHING} 写入 market_tick：
 * 直接 COPY 进 market_tick 的话，一条重复就会让整批失败。所以同一批数据重试多少次都只写入一次。
 * 缺少的日分区在写入前创建。
 */
@Component
public class TickWriter {

    /** 写入结果：inserted 小于 received 的部分是已经存在的重复成交。 */
    public record Result(int received, int inserted) {
        public int duplicates() {
            return received - inserted;
        }
    }

    private static final String CREATE_STAGE = """
            CREATE TEMP TABLE IF NOT EXISTS market_tick_stage (
                symbol VARCHAR(32), ts TIMESTAMPTZ, seq BIGINT,
                price NUMERIC(20, 8), size NUMERIC(24, 8), side CHAR(1))""";
    private static final String COPY_STAGE =
            "COPY market_tick_stage (symbol, ts, seq, price, size, side) FROM STDIN (FORMAT csv)";
    /**
     * 写入 market_tick，并把<b>真正新写入</b>的成交（RETURNING 只返回没冲突的行）累加进 1 分钟线和日线。
     * 重复的成交被 ON CONFLICT 挡掉，不会进入聚合，所以 K 线和 market_tick 始终一致。返回新写入的笔数。
     * <p>
     * 前提是只有一个写入者（现在只有 {@link MarketDataReplayRunner}）：两个 CTE 的执行顺序 PostgreSQL 不保证，
     * 多个写入者同时写同一只股票时可能互相等待对方的行锁而死锁。每张表内部按 (symbol, 时间桶) 排序加锁；
     * 以后接入第二个数据源时，要么共用一个写入线程，要么把两张表拆成固定顺序的两条语句。
     */
    private static final String INSERT_TICKS_AND_BARS = """
            WITH ins AS (
                INSERT INTO market_tick (symbol, ts, seq, price, size, side, source)
                SELECT symbol, ts, seq, price, size, side, ? FROM market_tick_stage
                ON CONFLICT DO NOTHING
                RETURNING symbol, ts, seq, price, size
            ), bar_1m AS (
            %s
            ), bar_1d AS (
            %s
            )
            SELECT count(*) FROM ins""".formatted(
            upsertBar("market_bar_1m", "bucket", "date_trunc('minute', ts, 'UTC')"),
            upsertBar("market_bar_1d", "trade_date", "(ts AT TIME ZONE 'UTC')::date"));
    // 从 market_tick 取，不直接用暂存表：同一 (symbol, ts, seq) 在一批里出现多次且价格不同时，
    // market_tick 只留下其中一行，latest_quote 必须和它一致。本批的 ts 范围作为参数传入，让查询只扫涉及的日分区
    private static final String UPSERT_LATEST = """
            INSERT INTO latest_quote (symbol, ts, seq, price, size, source)
            SELECT DISTINCT ON (t.symbol) t.symbol, t.ts, t.seq, t.price, t.size, t.source
            FROM market_tick t JOIN market_tick_stage s ON (t.symbol, t.ts, t.seq) = (s.symbol, s.ts, s.seq)
            WHERE t.ts >= ? AND t.ts <= ?
            ORDER BY t.symbol, t.ts DESC, t.seq DESC
            ON CONFLICT (symbol) DO UPDATE
                SET ts = EXCLUDED.ts, seq = EXCLUDED.seq, price = EXCLUDED.price, size = EXCLUDED.size,
                    source = EXCLUDED.source, update_time = now()
                WHERE (latest_quote.ts, latest_quote.seq) < (EXCLUDED.ts, EXCLUDED.seq)""";

    private final DataSource dataSource;
    private final JdbcTemplate jdbc;
    private final TransactionTemplate tx;

    public TickWriter(DataSource dataSource, JdbcTemplate jdbc, PlatformTransactionManager transactionManager) {
        this.dataSource = dataSource;
        this.jdbc = jdbc;
        this.tx = new TransactionTemplate(transactionManager);
    }

    /** 写入一批成交；已经在事务里时加入当前事务。 */
    public Result write(List<Tick> ticks, String source) {
        if (ticks.isEmpty()) {
            return new Result(0, 0);
        }
        return tx.execute(status -> {
            ensurePartitions(ticks);
            jdbc.execute(CREATE_STAGE);
            jdbc.execute("TRUNCATE market_tick_stage");
            copy(ticks);
            long inserted = jdbc.queryForObject(INSERT_TICKS_AND_BARS, Long.class, source); // count(*) 是 bigint，总有一行
            // 边界取暂存表里实际存下的值：Instant 可以带纳秒，TIMESTAMPTZ 只到微秒，用 Java 侧的值可能漏掉最早一笔
            var range = jdbc.queryForMap("SELECT min(ts) AS lo, max(ts) AS hi FROM market_tick_stage");
            jdbc.update(UPSERT_LATEST, range.get("lo"), range.get("hi"));
            return new Result(ticks.size(), Math.toIntExact(inserted));
        });
    }

    /**
     * 把 ins 里的成交按 (symbol, 时间桶) 聚合，再合并进已有的 K 线：最高、最低取极值，量、额、笔数相加，
     * 开盘、收盘按 (ts, seq) 比较，只有更早（更晚）的成交才替换，乱序到达也不会弄错。
     */
    private static String upsertBar(String table, String keyColumn, String keyExpression) {
        return """
                    INSERT INTO %1$s AS b (symbol, %2$s, open, high, low, close, volume, turnover, trade_count,
                                           open_ts, open_seq, close_ts, close_seq)
                    SELECT symbol, %3$s,
                           (array_agg(price ORDER BY ts, seq))[1], max(price), min(price),
                           (array_agg(price ORDER BY ts DESC, seq DESC))[1],
                           sum(size), sum(price * size), count(*),
                           min(ts), (array_agg(seq ORDER BY ts, seq))[1],
                           max(ts), (array_agg(seq ORDER BY ts DESC, seq DESC))[1]
                    FROM ins
                    GROUP BY symbol, %3$s
                    ORDER BY symbol, %3$s
                    ON CONFLICT (symbol, %2$s) DO UPDATE SET
                        open = CASE WHEN (EXCLUDED.open_ts, EXCLUDED.open_seq) < (b.open_ts, b.open_seq)
                                    THEN EXCLUDED.open ELSE b.open END,
                        open_seq = CASE WHEN (EXCLUDED.open_ts, EXCLUDED.open_seq) < (b.open_ts, b.open_seq)
                                        THEN EXCLUDED.open_seq ELSE b.open_seq END,
                        open_ts = LEAST(b.open_ts, EXCLUDED.open_ts),
                        close = CASE WHEN (EXCLUDED.close_ts, EXCLUDED.close_seq) > (b.close_ts, b.close_seq)
                                     THEN EXCLUDED.close ELSE b.close END,
                        close_seq = CASE WHEN (EXCLUDED.close_ts, EXCLUDED.close_seq) > (b.close_ts, b.close_seq)
                                         THEN EXCLUDED.close_seq ELSE b.close_seq END,
                        close_ts = GREATEST(b.close_ts, EXCLUDED.close_ts),
                        high = GREATEST(b.high, EXCLUDED.high),
                        low = LEAST(b.low, EXCLUDED.low),
                        volume = b.volume + EXCLUDED.volume,
                        turnover = b.turnover + EXCLUDED.turnover,
                        trade_count = b.trade_count + EXCLUDED.trade_count,
                        update_time = now()""".formatted(table, keyColumn, keyExpression);
    }

    private void ensurePartitions(List<Tick> ticks) {
        TreeSet<LocalDate> days = new TreeSet<>();
        for (Tick tick : ticks) {
            days.add(LocalDate.ofInstant(tick.ts(), ZoneOffset.UTC));
        }
        for (LocalDate day : days) {
            jdbc.queryForList("SELECT market_tick_ensure_partition(?::date)", day.toString());
        }
    }

    private void copy(List<Tick> ticks) {
        StringBuilder csv = new StringBuilder(ticks.size() * 64);
        for (Tick t : ticks) {
            // Tick 已校验过 symbol 不含逗号、引号和换行，可以直接拼接；side 为空时写空字段，COPY 读成 NULL
            csv.append(t.symbol()).append(',')
                    .append(t.ts()).append(',')
                    .append(t.seq()).append(',')
                    .append(t.price().toPlainString()).append(',')
                    .append(t.size().toPlainString()).append(',')
                    .append(t.side() == null ? "" : t.side()).append('\n');
        }
        Connection connection = DataSourceUtils.getConnection(dataSource);
        try {
            connection.unwrap(PGConnection.class).getCopyAPI().copyIn(COPY_STAGE, new StringReader(csv.toString()));
        } catch (SQLException e) {
            throw new IllegalStateException("COPY market_tick_stage 失败：" + e.getMessage(), e);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        } finally {
            DataSourceUtils.releaseConnection(connection, dataSource);
        }
    }
}
