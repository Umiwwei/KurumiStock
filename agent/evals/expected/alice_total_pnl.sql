-- eval_alice 全部持仓的浮动盈亏合计
SELECT sum((q.price - p.entry_price) * p.quantity)
FROM user_positions p
JOIN users u ON u.user_id = p.user_id
JOIN latest_quote q ON q.symbol = p.symbol
WHERE u.username = 'eval_alice' AND p.status = 'OPEN';
