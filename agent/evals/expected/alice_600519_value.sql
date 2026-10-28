-- eval_alice 持有的贵州茅台按最新价计算的市值
SELECT p.quantity * (SELECT new_price FROM stock_data_realtime WHERE stock_number = '600519' ORDER BY get_time DESC LIMIT 1)
FROM user_positions p JOIN users u ON u.user_id = p.user_id
WHERE u.username = 'eval_alice' AND p.symbol = '600519';
