-- 平安银行最近 5 个交易日的最高收盘价
SELECT max(close) FROM (
    SELECT close FROM market_bar_1d WHERE symbol = '000001' ORDER BY trade_date DESC LIMIT 5) t;
