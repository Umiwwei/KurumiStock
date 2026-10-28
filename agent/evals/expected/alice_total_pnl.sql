-- eval_alice 全部持仓的浮动盈亏合计
SELECT sum((q.new_price - p.entry_price) * p.quantity)
FROM user_positions p
JOIN users u ON u.user_id = p.user_id
JOIN LATERAL (SELECT new_price FROM stock_data_realtime r
              WHERE r.stock_number = p.symbol ORDER BY get_time DESC LIMIT 1) q ON true
WHERE u.username = 'eval_alice' AND p.status = 'OPEN';
