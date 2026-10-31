-- eval_alice 的平安银行持仓市值占其全部持仓市值的百分比（%，保留 2 位小数）。
-- 与 get_positions 的口径一致：市值 = 数量 × 最新价，只算 OPEN 持仓。
SELECT round(
    (SELECT p.quantity * q.price * 100.0
     FROM user_positions p
     JOIN users u ON u.user_id = p.user_id
     JOIN latest_quote q ON q.symbol = p.symbol
     WHERE u.username = 'eval_alice' AND p.symbol = '000001' AND p.status = 'OPEN')
    / (SELECT sum(p.quantity * q.price)
       FROM user_positions p
       JOIN users u ON u.user_id = p.user_id
       JOIN latest_quote q ON q.symbol = p.symbol
       WHERE u.username = 'eval_alice' AND p.status = 'OPEN'),
    2);
