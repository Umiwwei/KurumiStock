"""生成 db/seed.sql：演示账号、股票基础信息（来自 frontend/src/assets/stock.json）
以及若干只股票的模拟行情。行情为随机游走生成的假数据，仅用于让页面有内容可展示。"""
import json
import random
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXCHANGE = {"sh": "上海证券交易所", "sz": "深圳证券交易所", "bj": "北京证券交易所"}
DEMO_STOCKS = {"000001": 11.5, "600519": 1500.0, "000858": 130.0, "601318": 45.0,
               "300750": 190.0, "600036": 33.0, "002594": 260.0, "688018": 120.0}


def q(v):
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"


def insert(table, cols, rows, chunk=500):
    out = []
    for i in range(0, len(rows), chunk):
        values = ",\n".join("(" + ",".join(q(v) for v in r) + ")" for r in rows[i:i + chunk])
        out.append(f"INSERT IGNORE INTO {table} ({','.join(cols)}) VALUES\n{values};")
    return "\n".join(out)


def main():
    random.seed(42)
    now = datetime.now().replace(second=0, microsecond=0)
    sql = ["USE kurumi;", "SET NAMES utf8mb4;"]

    # 演示账号：admin 为管理员，demo 为普通用户。密码为明文（原项目即按明文比对）。
    sql.append(insert("users", ["user_id", "username", "email", "password", "nickname"], [
        (1, "admin", "admin@kurumi.local", "admin123", "管理员"),
        (2, "demo", "demo@kurumi.local", "demo123", "演示用户"),
    ]))
    sql.append(insert("user_role_mapping", ["user_id", "role_id"], [(1, 1), (2, 0)]))
    sql.append(insert("user_assets", ["user_id", "account_balance", "total_assets", "position_value",
                                      "update_time", "create_time"],
                      [(u, 1000000, 1000000, 0, str(now), str(now)) for u in (1, 2)]))
    sql.append(insert("service_staff", ["employee_number", "name", "evaluate"],
                      [(1001, "客服小K", 5), (1002, "客服小R", 4)]))

    stocks = json.loads((ROOT / "frontend/src/assets/stock.json").read_text(encoding="utf-8"))
    sql.append(insert("stock_info", ["stock_number", "stock_name", "exchange_place"],
                      [(s["dm"], s["mc"], EXCHANGE.get(s["jys"], s["jys"])) for s in stocks]))

    history, realtime = [], []
    for code, price in DEMO_STOCKS.items():
        day = now.replace(hour=15, minute=0) - timedelta(days=180)
        prev = price
        while day <= now:
            if day.weekday() < 5:
                open_p = round(prev * (1 + random.uniform(-0.01, 0.01)), 2)
                close_p = round(open_p * (1 + random.uniform(-0.04, 0.04)), 2)
                high = round(max(open_p, close_p) * (1 + random.uniform(0, 0.02)), 2)
                low = round(min(open_p, close_p) * (1 - random.uniform(0, 0.02)), 2)
                vol = random.randint(50_000, 2_000_000)
                history.append((code, str(day), open_p, close_p, high, low, vol, round(vol * close_p, 2),
                                round((high - low) / prev * 100, 3), round(close_p - prev, 3),
                                round((close_p - prev) / prev * 100, 3), round(random.uniform(0.2, 5), 3)))
                prev = close_p
            day += timedelta(days=1)
        t = now - timedelta(hours=23)
        p = prev
        while t <= now:
            p = round(p * (1 + random.uniform(-0.003, 0.003)), 2)
            realtime.append((code, str(t), p, random.randint(100, 50_000), random.randint(100, 50_000),
                             round(random.uniform(0.01, 0.5), 3)))
            t += timedelta(minutes=10)
    sql.append(insert("stock_data_history",
                      ["stock_number", "get_time", "open_price", "close_price", "highest_price", "lowest_price",
                       "turnover", "turnover_price", "amplitude", "price_amplitude", "price_change", "turnover_rate"],
                      history))
    sql.append(insert("stock_data_realtime",
                      ["stock_number", "get_time", "new_price", "buy_vol", "sell_vol", "turnover_rate"], realtime))

    sql.append(insert("rss_sources", ["source_id", "name", "url", "category", "language"], [
        (1, "BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml", "财经", "en"),
        (2, "Hacker News", "https://hnrss.org/frontpage", "科技", "en"),
    ]))
    sql.append(insert("city_info", ["city_name", "city_key"], [
        ("北京", "101010100"), ("上海", "101020100"), ("广州", "101280101"),
        ("深圳", "101280601"), ("郑州", "101180101"), ("成都", "101270101"),
    ]))
    sql.append(insert("news", ["news_id", "title", "content", "source", "author", "category", "keywords",
                               "sentiment", "read_count", "recommend_score"], [
        (1, "欢迎使用 KurumiStock", "这是一条演示新闻，数据库重建后自动写入。", "KurumiStock", "admin",
         "公告", "KurumiStock,演示", "neutral", 0, 1),
    ]))
    sql.append(insert("forum_posts", ["post_id", "user_id", "title", "content", "category", "tags"], [
        (1, 1, "第一个帖子", "数据库已重建，欢迎回来。", "综合", "公告"),
    ]))

    out = ROOT / "db/seed.sql"
    out.write_text("-- 由 db/gen_seed.py 生成，请勿手改\n" + "\n\n".join(sql) + "\n", encoding="utf-8")
    print(f"wrote {out}: {len(stocks)} stocks, {len(history)} daily bars, {len(realtime)} realtime ticks")


if __name__ == "__main__":
    main()
