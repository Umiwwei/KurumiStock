-- eval_alice 的平安银行持仓市值占其全部持仓市值的百分比（%，保留 2 位小数）。
-- 与 get_positions 的口径一致：市值 = 数量 × 最新价，只算 OPEN 持仓。
-- 分母用 NULLIF(..., 0)：fixture 里 eval_alice 有 OPEN 持仓，但 fixture 变了时应返回 NULL 让断言失败，
-- 而不是除零抛数据库异常。
SELECT round(
    (SELECT p.quantity * q.price * 100.0
     FROM user_positions p
     JOIN users u ON u.user_id = p.user_id
     JOIN latest_quote q ON q.symbol = p.symbol
     WHERE u.username = 'eval_alice' AND p.symbol = '000001' AND p.status = 'OPEN')
    / NULLIF((SELECT sum(p.quantity * q.price)
       FROM user_positions p
       JOIN users u ON u.user_id = p.user_id
       JOIN latest_quote q ON q.symbol = p.symbol
       WHERE u.username = 'eval_alice' AND p.status = 'OPEN'), 0),
    2);
