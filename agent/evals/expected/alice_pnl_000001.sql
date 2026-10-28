-- eval_alice 持有平安银行的浮动盈亏 = (最新价 - 成本价) × 数量
SELECT (q.new_price - p.entry_price) * p.quantity
FROM user_positions p
JOIN users u ON u.user_id = p.user_id
JOIN LATERAL (SELECT new_price FROM stock_data_realtime r
              WHERE r.stock_number = p.symbol ORDER BY get_time DESC LIMIT 1) q ON true
WHERE u.username = 'eval_alice' AND p.symbol = '000001';
