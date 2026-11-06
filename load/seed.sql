-- 压测账号 load_0001 ...，密码和演示账号 demo 相同，初始资金和注册时一样（AuthService.INITIAL_BALANCE）。
-- 只给 load/run.sh 新建的独立库使用；holdings 指定每个账号的初始持仓种类数。
SET search_path TO biz;

-- 最新价固定，防止演示数据里的随机价格改变各轮交易金额。分时线仍用 dev 演示数据。
WITH prices AS (
    SELECT symbol, 100 + row_number() OVER (ORDER BY symbol) AS price FROM latest_quote
)
UPDATE latest_quote q SET price = p.price FROM prices p WHERE q.symbol = p.symbol;

INSERT INTO users (username, email, password, status)
SELECT format('load_%s', lpad(n::text, greatest(4, length(n::text)), '0')),
       format('load_%s@load.test', lpad(n::text, greatest(4, length(n::text)), '0')),
       (SELECT password FROM users WHERE username = 'demo'),
       'active'
FROM generate_series(1, :users) AS n
ON CONFLICT DO NOTHING;

INSERT INTO user_role_mapping (user_id, role_id)
SELECT user_id, 0 FROM users WHERE username LIKE 'load\_%'
ON CONFLICT DO NOTHING;

INSERT INTO user_assets (user_id, account_balance, total_assets, position_value, create_time, update_time)
SELECT user_id, 1000000, 1000000, 0, now(), now() FROM users WHERE username LIKE 'load\_%'
ON CONFLICT DO NOTHING;

CREATE EXTENSION IF NOT EXISTS pg_stat_statements SCHEMA public;

CREATE SCHEMA load_test;
CREATE TABLE load_test.config (
    holdings integer NOT NULL CHECK (holdings >= 0),
    available integer NOT NULL CHECK (available >= holdings)
);
INSERT INTO load_test.config SELECT :holdings, count(*) FROM latest_quote;

INSERT INTO user_positions (user_id, symbol, quantity, entry_price, entry_time, status)
SELECT u.user_id, q.symbol, 10, q.price, now(), 'open'
FROM users u CROSS JOIN (SELECT symbol, price FROM latest_quote ORDER BY symbol LIMIT :holdings) q
WHERE u.username LIKE 'load\_%';

-- 起始快照供压测后对账；只存在这次临时库里，不进入业务迁移。
CREATE TABLE load_test.initial_assets AS
SELECT a.user_id, a.account_balance FROM user_assets a JOIN users u USING (user_id)
WHERE u.username LIKE 'load\_%';
CREATE TABLE load_test.initial_positions AS
SELECT p.user_id, p.symbol, sum(p.quantity) AS quantity, sum(p.quantity * p.entry_price) AS cost_value
FROM user_positions p JOIN load_test.initial_assets a USING (user_id)
GROUP BY p.user_id, p.symbol;

-- 独立 SQL oracle：按实际初始持仓与业务价格精度算出期望值，不重新推断选股顺序和数量。
CREATE TABLE load_test.expected_assets AS
SELECT a.user_id, a.account_balance AS cash,
       round(coalesce(sum(CASE WHEN round(q.price, 3) > 0 THEN round(q.price, 3) * p.quantity
                               ELSE p.cost_value END), 0), 2) AS position_value
FROM load_test.initial_assets a
LEFT JOIN load_test.initial_positions p USING (user_id)
LEFT JOIN latest_quote q ON q.symbol = p.symbol
GROUP BY a.user_id, a.account_balance;
