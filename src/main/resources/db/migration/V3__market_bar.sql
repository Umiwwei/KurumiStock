-- 从 market_tick 聚合的 1 分钟线和日线，设计见 docs/adr/0010-incremental-bars-in-tick-write.md。
-- 由 TickWriter 在写入 market_tick 的同一事务里增量更新，只累加这一批里真正新写入的成交，
-- 所以重放、重试不会重复计数。分钟和日期都按 UTC 划分。

-- ---------------------------------------------------------------- 1 分钟线
-- open/close 取 (ts, seq) 最早/最晚的那笔；open_ts/open_seq/close_ts/close_seq 记下它们，
-- 乱序到达的成交（比如两路数据源、或者回补）也能正确合并。
-- CHECK 约束兜底：聚合写错（开盘收盘落在高低之外、量为 0）时整批写入失败，而不是悄悄存下错数据。
CREATE TABLE market_bar_1m (
    symbol      VARCHAR(32)    NOT NULL,
    bucket      TIMESTAMPTZ    NOT NULL,          -- 这一分钟的开始（UTC）
    open        NUMERIC(20, 8) NOT NULL,
    high        NUMERIC(20, 8) NOT NULL,
    low         NUMERIC(20, 8) NOT NULL,
    close       NUMERIC(20, 8) NOT NULL,
    volume      NUMERIC        NOT NULL,          -- 成交量之和，不限精度：累加后可能超过 NUMERIC(24,8)
    turnover    NUMERIC        NOT NULL,          -- 成交额之和（price × size），VWAP = turnover / volume
    trade_count BIGINT         NOT NULL,
    open_ts     TIMESTAMPTZ    NOT NULL,
    open_seq    BIGINT         NOT NULL,
    close_ts    TIMESTAMPTZ    NOT NULL,
    close_seq   BIGINT         NOT NULL,
    update_time TIMESTAMPTZ    NOT NULL DEFAULT now(),
    CHECK (low <= high AND open BETWEEN low AND high AND close BETWEEN low AND high),
    CHECK (volume > 0 AND turnover > 0 AND trade_count > 0),
    PRIMARY KEY (symbol, bucket)
);

-- ---------------------------------------------------------------- 日线
CREATE TABLE market_bar_1d (
    symbol      VARCHAR(32)    NOT NULL,
    trade_date  DATE           NOT NULL,          -- UTC 日期，和 market_tick 的分区一致
    open        NUMERIC(20, 8) NOT NULL,
    high        NUMERIC(20, 8) NOT NULL,
    low         NUMERIC(20, 8) NOT NULL,
    close       NUMERIC(20, 8) NOT NULL,
    volume      NUMERIC        NOT NULL,
    turnover    NUMERIC        NOT NULL,
    trade_count BIGINT         NOT NULL,
    open_ts     TIMESTAMPTZ    NOT NULL,
    open_seq    BIGINT         NOT NULL,
    close_ts    TIMESTAMPTZ    NOT NULL,
    close_seq   BIGINT         NOT NULL,
    update_time TIMESTAMPTZ    NOT NULL DEFAULT now(),
    CHECK (low <= high AND open BETWEEN low AND high AND close BETWEEN low AND high),
    CHECK (volume > 0 AND turnover > 0 AND trade_count > 0),
    PRIMARY KEY (symbol, trade_date)
);

-- ---------------------------------------------------------------- 回补已有的成交
-- 迁移之前已经写进 market_tick 的成交（还没过保留期的部分）一次性聚合进来。
-- 逐笔默认只保留 7 天，现有环境里只有回放产生的少量数据，在迁移事务里直接做。
INSERT INTO market_bar_1m (symbol, bucket, open, high, low, close, volume, turnover, trade_count,
                           open_ts, open_seq, close_ts, close_seq)
SELECT symbol, date_trunc('minute', ts, 'UTC'),
       (array_agg(price ORDER BY ts, seq))[1], max(price), min(price),
       (array_agg(price ORDER BY ts DESC, seq DESC))[1],
       sum(size), sum(price * size), count(*),
       min(ts), (array_agg(seq ORDER BY ts, seq))[1],
       max(ts), (array_agg(seq ORDER BY ts DESC, seq DESC))[1]
FROM market_tick
GROUP BY symbol, date_trunc('minute', ts, 'UTC');

-- 日线从刚回补的 1 分钟线汇总，market_tick 只扫一遍。一天最多 1440 根分钟线，数组很小。
INSERT INTO market_bar_1d (symbol, trade_date, open, high, low, close, volume, turnover, trade_count,
                           open_ts, open_seq, close_ts, close_seq)
SELECT symbol, (bucket AT TIME ZONE 'UTC')::date,
       (array_agg(open ORDER BY open_ts, open_seq))[1], max(high), min(low),
       (array_agg(close ORDER BY close_ts DESC, close_seq DESC))[1],
       sum(volume), sum(turnover), sum(trade_count),
       min(open_ts), (array_agg(open_seq ORDER BY open_ts, open_seq))[1],
       max(close_ts), (array_agg(close_seq ORDER BY close_ts DESC, close_seq DESC))[1]
FROM market_bar_1m
GROUP BY symbol, (bucket AT TIME ZONE 'UTC')::date;
