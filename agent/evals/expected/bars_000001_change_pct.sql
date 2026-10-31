-- 平安银行最近 5 个交易日的涨幅（%）：最后一天收盘价相对第一天收盘价
WITH last5 AS (
    SELECT trade_date, close FROM market_bar_1d WHERE symbol = '000001' ORDER BY trade_date DESC LIMIT 5)
SELECT round(((SELECT close FROM last5 ORDER BY trade_date DESC LIMIT 1)
             / (SELECT close FROM last5 ORDER BY trade_date LIMIT 1) - 1) * 100, 2);
