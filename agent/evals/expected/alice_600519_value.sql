-- eval_alice 持有的贵州茅台按最新价计算的市值
SELECT p.quantity * (SELECT price FROM latest_quote WHERE symbol = '600519')
FROM user_positions p JOIN users u ON u.user_id = p.user_id
WHERE u.username = 'eval_alice' AND p.symbol = '600519';
