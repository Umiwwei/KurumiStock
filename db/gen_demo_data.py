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

-- 日 K：最近 180 天的工作日，随机游走；已有数据的股票跳过
INSERT INTO stock_data_history (stock_number, get_time, open_price, close_price, highest_price, lowest_price,
                                turnover, turnover_price, amplitude, price_amplitude, price_change, turnover_rate)
WITH base(stock_number, price) AS (VALUES
{demo_bases}),
days AS (
    SELECT b.stock_number, b.price, d::date + time '15:00' AS get_time, (random() - 0.5) * 0.08 AS r
    FROM base b
    CROSS JOIN generate_series(current_date - 180, current_date, interval '1 day') AS d
    WHERE extract(isodow FROM d) < 6
      AND NOT EXISTS (SELECT 1 FROM stock_data_history h WHERE h.stock_number = b.stock_number)
),
walk AS (
    SELECT stock_number, get_time,
           round((price * exp(sum(ln(1 + r)) OVER w))::numeric, 2) AS close_price
    FROM days
    WINDOW w AS (PARTITION BY stock_number ORDER BY get_time)
),
bars AS (
    SELECT stock_number, get_time, close_price,
           COALESCE(lag(close_price) OVER (PARTITION BY stock_number ORDER BY get_time), close_price) AS open_price
    FROM walk
)
SELECT stock_number, get_time, open_price, close_price,
       round((greatest(open_price, close_price) * (1 + random() * 0.02))::numeric, 2),
       round((least(open_price, close_price) * (1 - random() * 0.02))::numeric, 2),
       vol, round(vol * close_price, 2),
       round(abs(close_price - open_price) / open_price * 100, 3),
       round(close_price - open_price, 3),
       round((close_price - open_price) / open_price * 100, 3),
       round((0.2 + random() * 4.8)::numeric, 3)
FROM (SELECT *, (50000 + random() * 1950000)::bigint AS vol FROM bars) t;

-- 分时：最近 23 小时每 10 分钟一条；数据超过一天就重新生成
DELETE FROM stock_data_realtime
WHERE stock_number IN ({demo_codes})
  AND (SELECT max(get_time) FROM stock_data_realtime) < now() - interval '1 day';

INSERT INTO stock_data_realtime (stock_number, get_time, new_price, buy_vol, sell_vol, turnover_rate)
WITH last_close AS (
    SELECT DISTINCT ON (stock_number) stock_number, close_price
    FROM stock_data_history WHERE stock_number IN ({demo_codes})
    ORDER BY stock_number, get_time DESC
),
ticks AS (
    SELECT l.stock_number, l.close_price, t AS get_time, (random() - 0.5) * 0.006 AS r
    FROM last_close l
    CROSS JOIN generate_series(date_trunc('minute', now()) - interval '23 hours',
                               date_trunc('minute', now()), interval '10 minutes') AS t
    WHERE NOT EXISTS (SELECT 1 FROM stock_data_realtime s WHERE s.stock_number = l.stock_number)
)
SELECT stock_number, get_time,
       round((close_price * exp(sum(ln(1 + r)) OVER (PARTITION BY stock_number ORDER BY get_time)))::numeric, 2),
       (100 + random() * 49900)::bigint, (100 + random() * 49900)::bigint,
       round((0.01 + random() * 0.49)::numeric, 3)
FROM ticks;
"""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(sql, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(stocks)} stocks, {len(DEMO_USERS)} users")


if __name__ == "__main__":
    main()
