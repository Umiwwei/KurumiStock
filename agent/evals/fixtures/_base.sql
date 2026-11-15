-- 所有评测用例共用的初始数据，装在 Flyway 迁移之后。时间固定，便于期望值稳定。
-- 用例自己的 fixture 在这之上追加数据。

INSERT INTO users (user_id, username, email, password, nickname) VALUES
    (1001, 'eval_alice', 'alice@eval.local', '$2a$10$evalplaceholderhashxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', '爱丽丝'),
    (1002, 'eval_bob',   'bob@eval.local',   '$2a$10$evalplaceholderhashxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', '鲍勃');
INSERT INTO user_role_mapping (user_id, role_id) VALUES (1001, 0), (1002, 0);

INSERT INTO user_assets (user_id, account_balance, total_assets, position_value, update_time, create_time) VALUES
    (1001, 200000.00, 225700.00, 25700.00, '2026-10-27 15:00', '2026-10-01 09:00'),
    (1002,  50000.00,  64500.00, 14500.00, '2026-10-27 15:00', '2026-10-01 09:00');

-- 期初流水，和上面的余额对应（余额列和流水合计要对得上）
INSERT INTO account_ledger (user_id, entry_type, amount, balance_after, frozen_after, created_at) VALUES
    (1001, 'opening', 200000.00, 200000.00, 0, '2026-10-01 09:00+08'),
    (1002, 'opening',  50000.00,  50000.00, 0, '2026-10-01 09:00+08');

INSERT INTO stock_info (stock_number, stock_name, exchange_place) VALUES
    ('000001', '平安银行', '深圳证券交易所'),
    ('000858', '五粮液',   '深圳证券交易所'),
    ('300750', '宁德时代', '深圳证券交易所'),
    ('600519', '贵州茅台', '上海证券交易所'),
    ('601318', '中国平安', '上海证券交易所');

-- 搜索词（V16）：拼音和首字母与 db/gen_stock_search_terms.py 生成的一致，别名取自 db/stock_aliases.csv
INSERT INTO stock_search_term (stock_number, kind, term) VALUES
    ('000001', 'pinyin', 'pinganyinhang'),  ('000001', 'initials', 'payh'),
    ('000858', 'pinyin', 'wuliangye'),      ('000858', 'initials', 'wly'),
    ('300750', 'pinyin', 'ningdeshidai'),   ('300750', 'initials', 'ndsd'),
    ('600519', 'pinyin', 'guizhoumaotai'),  ('600519', 'initials', 'gzmt'),
    ('601318', 'pinyin', 'zhongguopingan'), ('601318', 'initials', 'zgpa'),
    ('000858', 'alias', '五粮'),
    ('300750', 'alias', '宁王'),
    ('600519', 'alias', '茅台');

-- 每只股票的最新成交（latest_quote，北京时间 2026-10-27 15:00 = 07:00 UTC）
INSERT INTO latest_quote (symbol, ts, seq, price, size, source) VALUES
    ('000001', '2026-10-27 07:00:00+00', 1, 11.200,   12500, 'eval'),
    ('000858', '2026-10-27 07:00:00+00', 1, 132.500,   2900, 'eval'),
    ('300750', '2026-10-27 07:00:00+00', 1, 210.300,   5000, 'eval'),
    ('600519', '2026-10-27 07:00:00+00', 1, 1450.000,   950, 'eval'),
    ('601318', '2026-10-27 07:00:00+00', 1, 48.600,    6900, 'eval');

-- 平安银行最近 5 个交易日的日 K（market_bar_1d，交易日期是 UTC 日期）
INSERT INTO market_bar_1d (symbol, trade_date, open, high, low, close, volume, turnover, trade_count,
                           open_ts, open_seq, close_ts, close_seq) VALUES
    ('000001', '2026-10-21', 10.800, 10.950, 10.750, 10.900, 1200000, 10.900 * 1200000, 1, '2026-10-21 01:30:00+00', 1, '2026-10-21 07:00:00+00', 2),
    ('000001', '2026-10-22', 10.900, 11.000, 10.800, 10.850, 1100000, 10.850 * 1100000, 1, '2026-10-22 01:30:00+00', 1, '2026-10-22 07:00:00+00', 2),
    ('000001', '2026-10-23', 10.850, 11.100, 10.820, 11.050, 1500000, 11.050 * 1500000, 1, '2026-10-23 01:30:00+00', 1, '2026-10-23 07:00:00+00', 2),
    ('000001', '2026-10-26', 11.050, 11.180, 11.000, 11.100, 1300000, 11.100 * 1300000, 1, '2026-10-26 01:30:00+00', 1, '2026-10-26 07:00:00+00', 2),
    ('000001', '2026-10-27', 11.100, 11.250, 11.080, 11.200, 1400000, 11.200 * 1400000, 1, '2026-10-27 01:30:00+00', 1, '2026-10-27 07:00:00+00', 2);

INSERT INTO user_positions (user_id, symbol, quantity, entry_price, entry_time, status) VALUES
    (1001, '000001', 1000, 10.500,   '2026-10-20 10:00', 'OPEN'),
    (1001, '600519',   10, 1500.000, '2026-10-15 10:00', 'OPEN'),
    (1002, '600519',   10, 1600.000, '2026-10-10 10:00', 'OPEN');

INSERT INTO trade_records (user_id, symbol, order_type, trade_type, quantity, price, total_value, trade_time, status) VALUES
    (1001, '600519', 'MARKET', 'BUY',   10, 1500.000, 15000.00, '2026-10-15 10:00', 'EXECUTED'),
    (1001, '000001', 'MARKET', 'BUY', 1000,   10.500, 10500.00, '2026-10-20 10:00', 'EXECUTED'),
    (1002, '600519', 'MARKET', 'BUY',   10, 1600.000, 16000.00, '2026-10-10 10:00', 'EXECUTED');

INSERT INTO user_pick_stock (stock_number, user_id, pick_time, importance_rate) VALUES
    ('000858', 1001, '2026-10-18 09:30', 3),
    ('300750', 1001, '2026-10-19 09:30', 5);

INSERT INTO news (title, content, source, category, create_time) VALUES
    ('平安银行三季度净利润同比增长', '平安银行发布三季报，前三季度净利润同比增长 5.2%，不良率保持稳定。', '测试新闻社', '公司', '2026-10-24 18:00'),
    ('白酒板块午后走弱', '白酒板块午后震荡走弱，贵州茅台、五粮液小幅下跌。', '测试新闻社', '行业', '2026-10-27 13:30');

-- 长期记忆（P3）：评测用户都已看过记忆说明（D4 先告知、后保存），MEMORY_ENABLED=true 时 Agent 才会注入和抽取；
-- 默认关闭时 Agent 不调记忆接口，这两行不影响任何用例
INSERT INTO user_memory_settings (user_id, enabled, notice_acknowledged_at) VALUES
    (1001, true, '2026-10-01 09:00'),
    (1002, true, '2026-10-01 09:00');

-- 让后续用例 fixture 里不带 id 的插入不和上面冲突
SELECT setval(pg_get_serial_sequence('users', 'user_id'), 2000);
