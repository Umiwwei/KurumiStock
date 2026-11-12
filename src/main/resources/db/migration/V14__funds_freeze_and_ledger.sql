-- 资金冻结与资金流水（docs/cases/funds-integrity.md）。
--
-- 1. user_assets.frozen_balance：限价买单下单时从可用余额（account_balance）划到这里，成交或撤单时划回。
--    account_balance 的含义不变，仍然是「现在能花的钱」；总资产 = 可用 + 冻结 + 持仓市值。
-- 2. pending_orders.frozen_amount：这张挂单冻结了多少钱（限价 × 数量）。卖单为 NULL；
--    这次迁移之前下的买单也为 NULL，它们按原来的方式在成交时才扣可用余额。
-- 3. account_ledger：只追加的资金流水。每次改 account_balance / frozen_balance 都在同一个事务里写一行，
--    所以对任何账户都有：Σ amount = account_balance，Σ frozen_delta = frozen_balance。
ALTER TABLE user_assets
    ADD COLUMN frozen_balance NUMERIC(18, 2) NOT NULL DEFAULT 0 CHECK (frozen_balance >= 0);

ALTER TABLE pending_orders
    ADD COLUMN frozen_amount NUMERIC(18, 2) CHECK (frozen_amount >= 0);

CREATE TABLE account_ledger (
    ledger_id        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id          INT            NOT NULL,
    -- opening 开户（含这次迁移给已有账户补的期初）、buy 买入扣款、sell 卖出入账、
    -- freeze 冻结、unfreeze 解冻、adjust 管理员改余额或删除账户
    entry_type       VARCHAR(16)    NOT NULL
        CHECK (entry_type IN ('opening', 'buy', 'sell', 'freeze', 'unfreeze', 'adjust')),
    -- 可用余额的变化（有正负）和冻结金额的变化；冻结是 amount < 0、frozen_delta > 0，两者相加为 0
    amount           NUMERIC(18, 2) NOT NULL,
    frozen_delta     NUMERIC(18, 2) NOT NULL DEFAULT 0,
    -- 这一行写完之后的余额，查账时不用从头累加
    balance_after    NUMERIC(18, 2) NOT NULL,
    frozen_after     NUMERIC(18, 2) NOT NULL,
    symbol           VARCHAR(16),
    pending_order_id INT,
    created_at       TIMESTAMPTZ    NOT NULL DEFAULT now()
);

-- 查询形状：某个用户的流水按时间倒序；对账按用户汇总
CREATE INDEX idx_account_ledger_user ON account_ledger (user_id, ledger_id);

-- 已有账户补一行期初，对账等式从这一行开始成立
INSERT INTO account_ledger (user_id, entry_type, amount, balance_after, frozen_after)
SELECT user_id, 'opening', COALESCE(account_balance, 0), COALESCE(account_balance, 0), 0
FROM user_assets;
