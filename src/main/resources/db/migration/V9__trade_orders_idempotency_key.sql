-- P4 D5：助手下的单在 trade_orders 上再有一道防重复。值是待确认记录的 ID，交易页下的单这一列为空。
-- 真正保证只执行一次的是确认时的原子抢占，这个索引防的是以后代码写错。
ALTER TABLE trade_orders ADD COLUMN idempotency_key VARCHAR(64);

CREATE UNIQUE INDEX trade_orders_idempotency_key ON trade_orders (user_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
