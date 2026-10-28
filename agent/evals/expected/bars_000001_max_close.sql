-- 平安银行最近 5 个交易日的最高收盘价
SELECT max(close_price) FROM (
    SELECT close_price FROM stock_data_history WHERE stock_number = '000001' ORDER BY get_time DESC LIMIT 5) t;
