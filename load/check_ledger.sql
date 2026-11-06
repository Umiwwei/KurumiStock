-- 压测后核对账目（只看 load_ 账号）：每一行都是一个不一致，全部为 0 才算通过。
SET search_path TO biz;

WITH load_users AS (
    SELECT user_id FROM load_test.initial_assets
),
trades AS (
    SELECT t.user_id, t.symbol,
           sum(CASE WHEN t.trade_type = 'buy' THEN t.quantity ELSE -t.quantity END) AS qty,
           sum(CASE WHEN t.trade_type = 'buy' THEN -t.total_value ELSE t.total_value END) AS cash
    FROM trade_records t JOIN load_users u USING (user_id)
    WHERE t.status = 'EXECUTED'
    GROUP BY t.user_id, t.symbol
),
balance_diff AS (
    SELECT a.user_id
    FROM user_assets a
    JOIN load_users u USING (user_id)
    LEFT JOIN (SELECT user_id, sum(cash) AS cash FROM trades GROUP BY user_id) t USING (user_id)
    WHERE a.account_balance <> (SELECT account_balance FROM load_test.initial_assets i WHERE i.user_id = a.user_id)
                              + coalesce(t.cash, 0)
),
expected_positions AS (
    SELECT user_id, symbol, sum(qty) AS qty FROM (
        SELECT user_id, symbol, quantity AS qty FROM load_test.initial_positions
        UNION ALL SELECT user_id, symbol, qty FROM trades
    ) changes GROUP BY user_id, symbol
),
position_diff AS (
    SELECT coalesce(t.user_id, p.user_id) AS user_id
    FROM (SELECT * FROM expected_positions WHERE qty <> 0) t
    FULL JOIN (
        SELECT p.user_id, p.symbol, sum(p.quantity) AS qty
        FROM user_positions p JOIN load_users u USING (user_id)
        GROUP BY p.user_id, p.symbol
    ) p ON t.user_id = p.user_id AND t.symbol = p.symbol
    WHERE coalesce(t.qty, 0) <> coalesce(p.qty, 0)
)
SELECT 'executed_trades' AS item, count(*) AS n
    FROM trade_records t JOIN load_users u USING (user_id) WHERE t.status = 'EXECUTED'
UNION ALL SELECT 'balance_mismatch', count(*) FROM balance_diff
UNION ALL SELECT 'position_mismatch', count(*) FROM position_diff
UNION ALL SELECT 'negative_balance', count(*)
    FROM user_assets a JOIN load_users u USING (user_id) WHERE a.account_balance < 0
UNION ALL SELECT 'negative_position', count(*)
    FROM user_positions p JOIN load_users u USING (user_id) WHERE p.quantity < 0
UNION ALL SELECT 'missing_account', count(*) FROM load_users u
    LEFT JOIN user_assets a USING (user_id) WHERE a.user_id IS NULL;
