-- 平安银行最近 5 个交易日的涨幅（%）：最后一天收盘价相对第一天收盘价
WITH last5 AS (
    SELECT get_time, close_price FROM stock_data_history WHERE stock_number = '000001' ORDER BY get_time DESC LIMIT 5)
SELECT round(((SELECT close_price FROM last5 ORDER BY get_time DESC LIMIT 1)
             / (SELECT close_price FROM last5 ORDER BY get_time LIMIT 1) - 1) * 100, 2);
