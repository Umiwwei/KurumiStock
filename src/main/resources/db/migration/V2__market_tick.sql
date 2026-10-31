-- 逐笔行情与最新报价，设计见 docs/adr/0008-market-data-replay-and-tick-store.md。
-- 旧表 stock_data_realtime / stock_data_history 暂时保留，读取方切换后再处理。

-- ---------------------------------------------------------------- 逐笔成交
-- 按 ts 每天（UTC）一个分区，分区名 market_tick_pYYYYMMDD，由 market_tick_ensure_partition 创建。
-- (symbol, ts, seq) 唯一：重放或重试同一批数据不会重复写入。
CREATE TABLE market_tick (
    symbol  VARCHAR(32)    NOT NULL,
    ts      TIMESTAMPTZ    NOT NULL,          -- 成交时间（回放时已平移到回放时刻）
    seq     BIGINT         NOT NULL,          -- 数据源内的成交序号
    price   NUMERIC(20, 8) NOT NULL,
    size    NUMERIC(24, 8) NOT NULL,
    side    CHAR(1)        CHECK (side IN ('B', 'S')),  -- 主动方：B 买、S 卖，未知为 NULL
    source  VARCHAR(16)    NOT NULL,          -- replay / alpaca / ...
    recv_ts TIMESTAMPTZ    NOT NULL DEFAULT now(),  -- 入库时间，用来算延迟
    PRIMARY KEY (symbol, ts, seq)
) PARTITION BY RANGE (ts);

-- 创建 day 当天（UTC）的分区，已存在则跳过。可以并发调用。
CREATE OR REPLACE FUNCTION market_tick_ensure_partition(day DATE) RETURNS VOID AS $$
DECLARE
    part TEXT := 'market_tick_p' || to_char(day, 'YYYYMMDD');
BEGIN
    IF to_regclass(part) IS NOT NULL THEN
        RETURN;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('market_tick_partition'));
    EXECUTE format('CREATE TABLE IF NOT EXISTS %I PARTITION OF market_tick FOR VALUES FROM (%L) TO (%L)',
                   part, day::timestamp AT TIME ZONE 'UTC', (day + 1)::timestamp AT TIME ZONE 'UTC');
END;
$$ LANGUAGE plpgsql;

-- 删除 cutoff（UTC 日期）之前的整天分区，返回删除的个数。
CREATE OR REPLACE FUNCTION market_tick_drop_partitions_before(cutoff DATE) RETURNS INT AS $$
DECLARE
    part    TEXT;
    dropped INT := 0;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('market_tick_partition'));
    FOR part IN
        SELECT c.relname
        FROM pg_inherits i
        JOIN pg_class c ON c.oid = i.inhrelid
        WHERE i.inhparent = 'market_tick'::regclass
          AND c.relname ~ '^market_tick_p[0-9]{8}$'
          AND to_date(substr(c.relname, 14), 'YYYYMMDD') < cutoff
    LOOP
        EXECUTE format('DROP TABLE %I', part);
        dropped := dropped + 1;
    END LOOP;
    RETURN dropped;
END;
$$ LANGUAGE plpgsql;

-- ---------------------------------------------------------------- 最新报价
-- 每只股票一行，写入 market_tick 时同一事务更新；只有更新的成交才覆盖。
CREATE TABLE latest_quote (
    symbol      VARCHAR(32)    PRIMARY KEY,
    ts          TIMESTAMPTZ    NOT NULL,
    seq         BIGINT         NOT NULL,
    price       NUMERIC(20, 8) NOT NULL,
    size        NUMERIC(24, 8) NOT NULL,
    source      VARCHAR(16)    NOT NULL,
    update_time TIMESTAMPTZ    NOT NULL DEFAULT now()
);
