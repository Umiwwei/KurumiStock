"""生成开发环境演示数据：src/main/resources/db/demo/afterMigrate.sql

Flyway 在 dev 配置下每次迁移后执行这个脚本，所以里面的语句必须幂等。
股票基础信息来自 frontend/src/assets/stock.json；行情由 SQL 按当前时间随机生成，是假数据。
用法：python3 db/gen_demo_data.py（需要 bcrypt：pip install bcrypt）
"""
import json
from pathlib import Path

import bcrypt

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "src/main/resources/db/demo/afterMigrate.sql"
EXCHANGE = {"sh": "上海证券交易所", "sz": "深圳证券交易所", "bj": "北京证券交易所"}
DEMO_USERS = [  # (user_id, username, email, password, nickname, role_id)
    (1, "admin", "admin@kurumi.local", "admin123", "管理员", 1),
    (2, "demo", "demo@kurumi.local", "demo123", "演示用户", 0),
]
DEMO_STOCKS = {"000001": 11.5, "600519": 1500.0, "000858": 130.0, "601318": 45.0,
               "300750": 190.0, "600036": 33.0, "002594": 260.0, "688018": 120.0}


def q(v):
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def values(rows):
    return ",\n".join("(" + ", ".join(q(v) for v in r) + ")" for r in rows)


def reset_identity(table, column):
    return (f"SELECT setval(pg_get_serial_sequence('{table}', '{column}'), "
            f"(SELECT COALESCE(MAX({column}), 1) FROM {table}));")


def main():
    users = [(uid, name, email, bcrypt.hashpw(pw.encode(), bcrypt.gensalt(10)).decode(), nick)
             for uid, name, email, pw, nick, _ in DEMO_USERS]
    stocks = json.loads((ROOT / "frontend/src/assets/stock.json").read_text(encoding="utf-8"))
    demo_codes = ", ".join(q(c) for c in DEMO_STOCKS)
    demo_bases = values([(c, p) for c, p in DEMO_STOCKS.items()])

    sql = f"""-- 由 db/gen_demo_data.py 生成，请勿手改。仅 dev 配置加载，每次迁移后执行，语句均幂等。
-- 演示账号：{", ".join(f"{u[1]} / {u[3]}" for u in DEMO_USERS)}

INSERT INTO users (user_id, username, email, password, nickname) VALUES
{values(users)}
ON CONFLICT (username) DO NOTHING;
{reset_identity("users", "user_id")}

INSERT INTO user_role_mapping (user_id, role_id) VALUES
{values([(u[0], u[5]) for u in DEMO_USERS])}
ON CONFLICT (user_id) DO NOTHING;

INSERT INTO user_assets (user_id, account_balance, total_assets, position_value, update_time, create_time)
SELECT user_id, 1000000, 1000000, 0, now(), now() FROM users WHERE user_id IN (1, 2)
ON CONFLICT (user_id) DO NOTHING;

INSERT INTO service_staff (employee_number, name, evaluate) VALUES
(1001, '客服小K', 5),
(1002, '客服小R', 4)
ON CONFLICT (employee_number) DO NOTHING;

INSERT INTO city_info (city_name, city_key) VALUES
('北京', '101010100'), ('上海', '101020100'), ('广州', '101280101'),
('深圳', '101280601'), ('郑州', '101180101'), ('成都', '101270101')
ON CONFLICT (city_name) DO NOTHING;

INSERT INTO rss_sources (source_id, name, url, category, language) VALUES
(1, 'BBC Business', 'https://feeds.bbci.co.uk/news/business/rss.xml', '财经', 'en'),
(2, 'Hacker News', 'https://hnrss.org/frontpage', '科技', 'en')
ON CONFLICT (source_id) DO NOTHING;
{reset_identity("rss_sources", "source_id")}

INSERT INTO news (news_id, title, content, source, author, category, keywords, sentiment) VALUES
(1, '欢迎使用 KurumiStock', '这是一条演示新闻。', 'KurumiStock', 'admin', '公告', 'KurumiStock,演示', 'neutral')
ON CONFLICT (news_id) DO NOTHING;
{reset_identity("news", "news_id")}

INSERT INTO forum_posts (post_id, user_id, title, content, category, tags) VALUES
(1, 1, '第一个帖子', '欢迎来到 KurumiStock 论坛。', '综合', '公告')
ON CONFLICT (post_id) DO NOTHING;
{reset_identity("forum_posts", "post_id")}

INSERT INTO stock_info (stock_number, stock_name, exchange_place) VALUES
{values([(s["dm"], s["mc"], EXCHANGE.get(s["jys"], s["jys"])) for s in stocks])}
ON CONFLICT (stock_number) DO NOTHING;

-- 演示行情写进新表（ADR 0008、0010）：日线 market_bar_1d、分时 market_bar_1m、最新价 latest_quote。
-- 直接写 K 线，不经过 market_tick；时间都是 UTC，A 股 09:30～15:00（北京时间）是 01:30～07:00 UTC。
-- 分时是最近两个工作日 A 股交易时段（北京时间 09:30～11:30、13:00～15:00）每分钟一根，日线只有工作日。
-- 某只股票的分时是一天多以前生成的，就把这只股票的行情整体重新生成（按生成时间判断：周末时最新一根分时本来就在周五）。
-- 按股票判断：哪只股票的分时旧了，就只重新生成那一只
DELETE FROM market_bar_1m m
WHERE m.symbol IN ({demo_codes})
  AND (SELECT max(update_time) FROM market_bar_1m x WHERE x.symbol = m.symbol) < now() - interval '1 day';
DELETE FROM market_bar_1d d
WHERE d.symbol IN ({demo_codes}) AND NOT EXISTS (SELECT 1 FROM market_bar_1m m WHERE m.symbol = d.symbol);
DELETE FROM latest_quote q
WHERE q.symbol IN ({demo_codes}) AND q.source = 'demo'
  AND NOT EXISTS (SELECT 1 FROM market_bar_1m m WHERE m.symbol = q.symbol);

-- 日线：分时开始那天之前 180 天的工作日，随机游走；已有日线的股票跳过
INSERT INTO market_bar_1d (symbol, trade_date, open, high, low, close, volume, turnover, trade_count,
                           open_ts, open_seq, close_ts, close_seq)
WITH base(symbol, price) AS (VALUES
{demo_bases}),
first_day AS (SELECT min(d) AS first_date FROM (SELECT g::date AS d
                  FROM generate_series((now() AT TIME ZONE 'UTC')::date - 6, (now() AT TIME ZONE 'UTC')::date, interval '1 day') AS g
                  WHERE extract(isodow FROM g) < 6 ORDER BY g DESC LIMIT 2) s),
days AS (
    SELECT b.symbol, b.price, g::date AS trade_date, (random() - 0.5) * 0.08 AS r
    FROM base b, first_day f
    CROSS JOIN generate_series(f.first_date - 180, f.first_date - 1, interval '1 day') AS g
    WHERE extract(isodow FROM g) < 6
      AND NOT EXISTS (SELECT 1 FROM market_bar_1d h WHERE h.symbol = b.symbol)
),
walk AS (
    SELECT symbol, trade_date,
           round((price * exp(sum(ln(1 + r)) OVER w))::numeric, 2) AS close
    FROM days
    WINDOW w AS (PARTITION BY symbol ORDER BY trade_date)
),
bars AS (
    SELECT symbol, trade_date, close,
           COALESCE(lag(close) OVER (PARTITION BY symbol ORDER BY trade_date), close) AS open,
           (50000 + random() * 1950000)::bigint AS vol
    FROM walk
)
SELECT symbol, trade_date, open,
       round((greatest(open, close) * (1 + random() * 0.02))::numeric, 2),
       round((least(open, close) * (1 - random() * 0.02))::numeric, 2),
       close, vol, round(vol * close, 2), vol / 100,
       trade_date + time '01:30' AT TIME ZONE 'UTC', 1, trade_date + time '07:00' AT TIME ZONE 'UTC', vol / 100
FROM bars;

-- 分时：从最近一根日线的收盘价开始随机游走
INSERT INTO market_bar_1m (symbol, bucket, open, high, low, close, volume, turnover, trade_count,
                           open_ts, open_seq, close_ts, close_seq)
WITH last_close AS (
    SELECT DISTINCT ON (symbol) symbol, close
    FROM market_bar_1d WHERE symbol IN ({demo_codes})
    ORDER BY symbol, trade_date DESC
),
minutes AS (
    SELECT l.symbol, l.close AS base, t AS bucket, (random() - 0.5) * 0.002 AS r
    FROM last_close l
    CROSS JOIN (SELECT g::date AS d
                  FROM generate_series((now() AT TIME ZONE 'UTC')::date - 6, (now() AT TIME ZONE 'UTC')::date, interval '1 day') AS g
                  WHERE extract(isodow FROM g) < 6 ORDER BY g DESC LIMIT 2) s
    CROSS JOIN generate_series(s.d + time '01:30', s.d + time '06:59', interval '1 minute') AS lt
    CROSS JOIN LATERAL (SELECT lt AT TIME ZONE 'UTC' AS t) x
    WHERE (lt::time < time '03:30' OR lt::time >= time '05:00')
      AND x.t <= now()
      AND NOT EXISTS (SELECT 1 FROM market_bar_1m m WHERE m.symbol = l.symbol)
),
walk AS (
    SELECT symbol, bucket, base,
           round((base * exp(sum(ln(1 + r)) OVER (PARTITION BY symbol ORDER BY bucket)))::numeric, 2) AS close
    FROM minutes
),
bars AS (
    SELECT symbol, bucket, close,
           COALESCE(lag(close) OVER (PARTITION BY symbol ORDER BY bucket), round(base, 2)) AS open,
           (100 + random() * 2900)::bigint AS vol
    FROM walk
)
SELECT symbol, bucket, open,
       round((greatest(open, close) * (1 + random() * 0.001))::numeric, 2),
       round((least(open, close) * (1 - random() * 0.001))::numeric, 2),
       close, vol, round(vol * close, 2), 1 + vol / 100,
       bucket, 1, bucket + interval '59 seconds', 1 + vol / 100
FROM bars;

-- 分时覆盖的日期，日线由分时汇总（和 V3 迁移回补的口径一样）
INSERT INTO market_bar_1d (symbol, trade_date, open, high, low, close, volume, turnover, trade_count,
                           open_ts, open_seq, close_ts, close_seq)
SELECT symbol, (bucket AT TIME ZONE 'UTC')::date,
       (array_agg(open ORDER BY open_ts, open_seq))[1], max(high), min(low),
       (array_agg(close ORDER BY close_ts DESC, close_seq DESC))[1],
       sum(volume), sum(turnover), sum(trade_count),
       min(open_ts), (array_agg(open_seq ORDER BY open_ts, open_seq))[1],
       max(close_ts), (array_agg(close_seq ORDER BY close_ts DESC, close_seq DESC))[1]
FROM market_bar_1m
WHERE symbol IN ({demo_codes})
GROUP BY symbol, (bucket AT TIME ZONE 'UTC')::date
ON CONFLICT (symbol, trade_date) DO NOTHING;

-- 最新价：最后一根分时的收盘价，市价单和撮合读这张表（ADR 0009）
INSERT INTO latest_quote (symbol, ts, seq, price, size, source)
SELECT DISTINCT ON (symbol) symbol, close_ts, close_seq, close, 100, 'demo'
FROM market_bar_1m WHERE symbol IN ({demo_codes})
ORDER BY symbol, bucket DESC
ON CONFLICT (symbol) DO NOTHING;
"""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(sql, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(stocks)} stocks, {len(DEMO_USERS)} users")


if __name__ == "__main__":
    main()
