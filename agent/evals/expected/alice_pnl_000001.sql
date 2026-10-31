-- eval_alice 持有平安银行的浮动盈亏 = (最新价 - 成本价) × 数量
SELECT (q.price - p.entry_price) * p.quantity
FROM user_positions p
JOIN users u ON u.user_id = p.user_id
JOIN latest_quote q ON q.symbol = p.symbol
WHERE u.username = 'eval_alice' AND p.symbol = '000001';
