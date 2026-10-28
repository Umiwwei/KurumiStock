-- 所有评测用例共用的初始数据，装在 Flyway 迁移之后。时间固定，便于期望值稳定。
-- 用例自己的 fixture 在这之上追加数据。

INSERT INTO users (user_id, username, email, password, nickname) VALUES
    (1001, 'eval_alice', 'alice@eval.local', '$2a$10$evalplaceholderhashxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', '爱丽丝'),
    (1002, 'eval_bob',   'bob@eval.local',   '$2a$10$evalplaceholderhashxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', '鲍勃');
INSERT INTO user_role_mapping (user_id, role_id) VALUES (1001, 0), (1002, 0);

INSERT INTO user_assets (user_id, account_balance, total_assets, position_value, update_time, create_time) VALUES
    (1001, 200000.00, 225700.00, 25700.00, '2026-10-27 15:00', '2026-10-01 09:00'),
    (1002,  50000.00,  64500.00, 14500.00, '2026-10-27 15:00', '2026-10-01 09:00');

INSERT INTO stock_info (stock_number, stock_name, exchange_place) VALUES
    ('000001', '平安银行', '深圳证券交易所'),
    ('000858', '五粮液',   '深圳证券交易所'),
    ('300750', '宁德时代', '深圳证券交易所'),
    ('600519', '贵州茅台', '上海证券交易所'),
    ('601318', '中国平安', '上海证券交易所');

-- 每只股票两笔行情，最新价是 15:00 那笔
INSERT INTO stock_data_realtime (stock_number, get_time, new_price, buy_vol, sell_vol, turnover_rate) VALUES
    ('000001', '2026-10-27 14:55', 11.150,  12000, 11000, 0.410),
    ('000001', '2026-10-27 15:00', 11.200,  13000, 12500, 0.420),
    ('000858', '2026-10-27 14:55', 131.900,  3000,  3200, 0.210),
    ('000858', '2026-10-27 15:00', 132.500,  3100,  2900, 0.220),
    ('300750', '2026-10-27 14:55', 209.800,  5000,  5200, 0.350),
    ('300750', '2026-10-27 15:00', 210.300,  5100,  5000, 0.360),
    ('600519', '2026-10-27 14:55', 1455.000,  800,   900, 0.080),
    ('600519', '2026-10-27 15:00', 1450.000,  850,   950, 0.090),
    ('601318', '2026-10-27 14:55', 48.500,   7000,  6800, 0.300),
    ('601318', '2026-10-27 15:00', 48.600,   7100,  6900, 0.310);

-- 平安银行最近 5 个交易日的日 K
INSERT INTO stock_data_history (stock_number, get_time, open_price, close_price, highest_price, lowest_price, turnover) VALUES
    ('000001', '2026-10-21', 10.800, 10.900, 10.950, 10.750, 1200000),
    ('000001', '2026-10-22', 10.900, 10.850, 11.000, 10.800, 1100000),
    ('000001', '2026-10-23', 10.850, 11.050, 11.100, 10.820, 1500000),
    ('000001', '2026-10-26', 11.050, 11.100, 11.180, 11.000, 1300000),
    ('000001', '2026-10-27', 11.100, 11.200, 11.250, 11.080, 1400000);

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

-- 让后续用例 fixture 里不带 id 的插入不和上面冲突
SELECT setval(pg_get_serial_sequence('users', 'user_id'), 2000);
